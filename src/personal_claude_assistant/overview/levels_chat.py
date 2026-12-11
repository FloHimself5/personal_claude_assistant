# ruff: noqa: E501
"""Changing an automation level from chat (tool `automation_set_level`).

This instance only: applies through autonomy/levels.apply (live + admin overlay), refuses what the policy caps
(declared cap, kinds without an inverse, hard-never categories), posts a card with Undo (a durable action, so
the button works after a restart). Another instance, and feature on/off, stay in the admin app: the answer
points there."""

from __future__ import annotations

import asyncio
import logging
import re
from pathlib import Path
from typing import Any

from ..autonomy import levels as lv
from ..core.actions import durable_choices, register_action
from ..core.autonomy import HARD_NEVER, LEVELS, ActionKind, Policy, get_kind, kinds, rank
from ..core.feature_labels import FEATURE_GROUPS, feature_label
from ..core.interfaces import Card, CardButton, Channel, OutgoingMessage, send_with_actions
from .service import HIDDEN_KINDS, level_word, t

log = logging.getLogger(__name__)

UNDO_KIND = "overview.level_undo"
WORDS = {
    "off": "off", "aus": "off", "never": "off", "nie": "off", "stop": "off",
    "ask": "ask", "fragen": "ask", "nachfragen": "ask", "ask first": "ask", "erst fragen": "ask",
    "tell": "tell", "melden": "tell", "bescheid": "tell", "bescheid sagen": "tell", "do and tell": "tell",
    "silent": "silent", "still": "silent", "leise": "silent", "stumm": "silent", "automatic": "silent",
}  # fmt: skip
RISK_TEXT = {
    "pay": ("paying", "Bezahlen"),
    "delete_data": ("deleting data", "Daten löschen"),
    "read_partner_data": ("reading your partner's data", "Daten der Partnerin/des Partners lesen"),
    "send_external": ("sending to other people", "Senden an Außenstehende"),
}


def parse_level(text: Any) -> str:
    """'off|ask|tell|silent' or a German/plain word for it; '' when unknown."""
    w = re.sub(r"\s+", " ", str(text or "").strip().lower())
    return WORDS.get(w, "")


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9äöüß ]+", " ", text.lower().replace("_", " ").replace(".", " ")).strip()


def resolve_kind(name: str) -> tuple[ActionKind | None, list[ActionKind]]:
    """One kind for an exact name or plain words; else (None, candidates)."""
    raw = name.strip()
    if (k := get_kind(raw)) is not None:
        return k, []
    words = [w for w in _norm(raw).split() if len(w) > 1]
    if not words:
        return None, []
    scored: list[tuple[int, ActionKind]] = []
    for k in kinds():
        if k.name in HIDDEN_KINDS:
            continue
        hay = _norm(f"{k.name} {k.title}")
        hit = sum(1 for w in words if w in hay)
        if hit == len(words):
            scored.append((hit, k))
    scored.sort(key=lambda p: -p[0])
    if len(scored) == 1 or (len(scored) > 1 and scored[0][0] > scored[1][0]):
        return scored[0][1], []
    return None, [k for _, k in scored[:6]]


class LevelChanger:
    def __init__(
        self,
        autonomy: Any,
        base_dir: Path,
        own: str,
        channels: dict[str, Channel],
        admin_name: str = "the admin",
    ) -> None:
        self.autonomy = autonomy
        """() -> core/autonomy_service.Autonomy | None"""
        self.base_dir, self.own, self.channels, self.admin_name = base_dir, own, channels, admin_name
        register_action(UNDO_KIND, self._undo)

    # ---- pointers ------------------------------------------------------------------------------

    def admin_pointer(self, lang: str, person: str = "") -> str:
        who = person or t(lang, "<person>", "<Person>")
        return t(
            lang,
            f"That is set in the admin app: People -> {who} -> Features / Automations. Ask {self.admin_name}.",
            f"Das stellt man in der Admin-App ein: Personen -> {who} -> Funktionen / Automatik. Frag {self.admin_name}.",
        )

    async def _say(self, channel: Channel | None, chat_id: str, text: str, card: Card | None = None) -> None:
        if channel is None or not chat_id:
            return
        try:
            await channel.send(OutgoingMessage(chat_id, text, card=card))
        except Exception:  # noqa: BLE001 - the answer text still goes back to the model
            log.exception("overview: could not post the pointer")

    # ---- the change ----------------------------------------------------------------------------

    def refusal(self, k: ActionKind, level: str, lang: str) -> str:
        cap = k.cap
        why = ""
        for r in k.never:
            if HARD_NEVER[r] == cap:
                why = t(
                    lang,
                    f" ({RISK_TEXT[r][0]} is never fully automatic)",
                    f" ({RISK_TEXT[r][1]} läuft nie ganz automatisch)",
                )
                break
        else:
            if not k.reversible and not k.harmless:
                why = t(lang, " (it can't be undone)", " (lässt sich nicht rückgängig machen)")
        return t(
            lang,
            f"Not changed: {k.title or k.name} can't go above {level_word(cap, lang)}{why}, so not {level_word(level, lang)}.",
            f"Nicht geändert: {k.title or k.name} geht nicht über {level_word(cap, lang)}{why} hinaus, also nicht {level_word(level, lang)}.",
        )

    async def set_level(
        self,
        name: str,
        level_text: str,
        *,
        instance: str = "",
        channel: Channel | None = None,
        chat_id: str = "",
        lang: str = "en",
    ) -> str:
        if instance and instance not in ("", self.own):
            text = self.admin_pointer(lang, instance)
            await self._say(channel, chat_id, text)
            return text
        level = parse_level(level_text)
        if not level:
            return t(
                lang,
                f"Unknown level. Use: {', '.join(LEVELS)}.",
                f"Unbekannte Stufe. Möglich: {', '.join(LEVELS)}.",
            )
        svc = self.autonomy()
        if svc is None:
            return t(lang, "Automations are not available here.", "Automatik gibt es hier nicht.")
        k, cands = resolve_kind(name)
        if k is None:
            if cands:
                return t(lang, "Which one? ", "Welche? ") + ", ".join(f"{c.name} ({c.title})" for c in cands)
            if _is_feature(name):
                text = self.admin_pointer(lang, self.own)
                await self._say(channel, chat_id, text)
                return (
                    t(
                        lang,
                        "Features are switched on/off by the admin only. ",
                        "Funktionen schaltet nur der Admin. ",
                    )
                    + text
                )
            return t(lang, f"No automation called {name!r}. /status all automations lists them.",
                     f"Keine Automatik namens {name!r}. /status all automatik listet sie.")  # fmt: skip
        pol: Policy = svc.policy
        if rank(level) > rank(k.cap):
            return self.refusal(k, level, lang)
        old_level, old_conf = pol.level_of(k.name), pol.levels.get(k.name)
        if old_level == level and old_conf == level:
            return t(lang, f"{k.title or k.name} is already {level_word(level, lang)}.",
                     f"{k.title or k.name} steht schon auf {level_word(level, lang)}.")  # fmt: skip
        try:
            await asyncio.to_thread(lv.apply, pol, self.base_dir, {"levels": {k.name: level}})
        except lv.LevelError as e:
            return t(lang, f"Not changed: {e}", f"Nicht geändert: {e}")
        audit = getattr(svc.log, "audit", None)
        if audit is not None:  # names and levels only
            try:
                await asyncio.to_thread(
                    audit.record, "chat", "autonomy.levels", self.own, {"levels": {k.name: level}}
                )
            except Exception:  # noqa: BLE001
                log.exception("overview: audit failed")
        text = t(lang, f"⚙ {k.title or k.name}: now {level_word(level, lang)} (was {level_word(old_level, lang)}); undo?",
                 f"⚙ {k.title or k.name}: jetzt {level_word(level, lang)} (vorher {level_word(old_level, lang)}). Rückgängig?")  # fmt: skip
        await self._card(channel, chat_id, lang, k, level, old_level, old_conf, text)
        return text

    async def _card(self, channel, chat_id, lang, k, level, old_level, old_conf, text) -> None:  # type: ignore[no-untyped-def]
        if channel is None or not chat_id:
            return
        payload = {"kind": k.name, "prev": old_conf, "channel": getattr(channel, "name", ""),
                   "chat_id": chat_id, "lang": lang}  # fmt: skip
        card = Card(
            title=f"{k.title or k.name}: {level_word(level, lang)}",
            subtitle=t(lang, f"was {level_word(old_level, lang)}", f"vorher {level_word(old_level, lang)}"),
            accent="ok",
            buttons=[CardButton(t(lang, "Undo", "Rückgängig"), "undo")],
            footer=t(lang, "Saved", "Gespeichert"),
        )
        actions = durable_choices({"undo": (UNDO_KIND, payload)})
        try:
            await send_with_actions(channel, chat_id, text, actions, card=card, once=True, importance="low")
        except Exception:  # noqa: BLE001 - the change is done; the card is a bonus
            log.exception("overview: could not post the card")

    async def _undo(self, p: dict[str, Any]) -> None:
        svc = self.autonomy()
        if svc is None:
            return
        prev = p.get("prev")
        await asyncio.to_thread(lv.apply, svc.policy, self.base_dir, {"levels": {str(p["kind"]): prev}})
        lang = str(p.get("lang", "en"))
        await self._say(
            self.channels.get(str(p.get("channel", ""))),
            str(p.get("chat_id", "")),
            t(lang, "Level restored.", "Stufe zurückgesetzt."),
        )


def _is_feature(name: str) -> bool:
    from ..core.features_registry import load_features

    n = _norm(name)
    names = {f.name for f in load_features()} | {x for _, group in FEATURE_GROUPS for x in group}
    return any(n in (_norm(f), _norm(feature_label(f)), _norm(feature_label(f, "de"))) for f in names)
