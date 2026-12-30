"""What the shared display and the person's own Jarvis say about "find a phone", in English and German."""

from __future__ import annotations

from typing import Any

from .kiosk_ring import ASKED, LIMIT, OFF, PAUSE, RINGING, STOPPED, UNREACHABLE

TEXTS: dict[str, tuple[str, str]] = {
    "whose": ("Whose phone? {names}?", "Wessen Handy? {names}?"),
    "or": (" or ", " oder "),
    "nobody": ("No phone can be rung from here.", "Von hier aus kann kein Handy klingeln."),
    "none": ("No phone is ringing.", "Es klingelt kein Handy."),
    "failed": ("That did not work.", "Das hat nicht geklappt."),
    ASKED: ("I am calling {name}'s phone.", "Ich rufe das Handy von {name}."),
    RINGING: (
        "{name}'s phone is ringing. Say stop when you have it.",
        "Das Handy von {name} klingelt. Sag Stopp, wenn du es hast.",
    ),
    STOPPED: ("{name}'s phone is quiet again.", "Das Handy von {name} ist wieder still."),
    UNREACHABLE: (
        "{name}'s phone is not reachable, so it is not ringing.",
        "Das Handy von {name} ist nicht erreichbar, es klingelt also nicht.",
    ),
    "seen": (" It was last seen {ago}.", " Zuletzt gesehen {ago}."),
    OFF: (
        "{name}'s phone cannot be rung from here.",
        "Das Handy von {name} kann von hier aus nicht klingeln.",
    ),
    PAUSE: (
        "{name}'s phone rang a moment ago. Try again in {wait} seconds.",
        "Das Handy von {name} wurde gerade erst gerufen. Versuch es in {wait} Sekunden noch einmal.",
    ),
    LIMIT: (
        "{name}'s phone rang very often in the last hour. Try again in {minutes} minutes.",
        "Das Handy von {name} hat in der letzten Stunde sehr oft geklingelt. Versuch es in {minutes} Minuten "
        "noch einmal.",
    ),
    "now": ("a moment ago", "gerade eben"),
    "min": ("{n} minutes ago", "vor {n} Minuten"),
    "hours": ("{n} hours ago", "vor {n} Stunden"),
    "days": ("{n} days ago", "vor {n} Tagen"),
    # the person's side
    "tell_title": ("Asked for at the kiosk", "Am Kiosk gesucht"),
    "tell": (
        "Asked for at the kiosk: somebody there is looking for this phone, so it rings. "
        "Not wanted? /kioskring off",
        "Am Kiosk gesucht: Dort sucht jemand dieses Handy, deshalb klingelt es. "
        "Nicht gewünscht? /kioskring off",
    ),
    "no_display": (
        "There is no shared display here that could ring your phone.",
        "Hier gibt es kein gemeinsames Display, das dein Handy klingeln lassen könnte.",
    ),
    "on": (
        "Anybody at the display at home can make your phone ring, at most 6 times an hour. The app must "
        'allow it, too: Settings, Notifications, "Let others ring my phone". Switch it off: /kioskring off',
        "Jeder am Display zu Hause kann dein Handy klingeln lassen, höchstens 6 Mal pro Stunde. Die App muss "
        'es auch erlauben: Einstellungen, Benachrichtigungen, "Andere dürfen mein Handy klingeln lassen". '
        "Ausschalten: /kioskring off",
    ),
    "off_mine": (
        "The display at home cannot make your phone ring. Switch it on: /kioskring on",
        "Das Display zu Hause kann dein Handy nicht klingeln lassen. Einschalten: /kioskring on",
    ),
}


def text(key: str, lang: str, **values: Any) -> str:
    return TEXTS[key][lang == "de"].format(**values)


def ago(seconds: float, lang: str) -> str:
    minutes = int(seconds // 60)
    if minutes < 2:
        return text("now", lang)
    if minutes < 120:
        return text("min", lang, n=minutes)
    if minutes < 48 * 60:
        return text("hours", lang, n=minutes // 60)
    return text("days", lang, n=minutes // 1440)


def line(state: dict[str, Any], name: str, lang: str, now: float) -> str:
    """One sentence for a state of `kiosk_ring.Desk.state`."""
    out = text(state["state"] or "none", lang, name=name, wait=state["wait"], minutes=-(-state["wait"] // 60))
    if state["seen"]:
        out += text("seen", lang, ago=ago(now - state["seen"], lang))
    return out
