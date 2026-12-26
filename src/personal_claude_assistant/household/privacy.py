# ruff: noqa: E501
""" "Who sees what": per area what the other person sees, what lies on the computer (and is technically open to
whoever runs it) and what stays private. Built from what this instance is really running with (share points,
the person's own switches), so the page cannot promise more than the setup keeps. Texts in English and German."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

log = logging.getLogger("assistant")

PRIVATE, PARTLY, SHARED, OFF = "private", "partly", "shared", "off"
Text = tuple[str, str]
"""(English, German)"""


@dataclass
class Facts:
    """What the page is written from (all read at request time, except the share points: they need a restart)."""

    me: str = "me"
    is_admin: bool = True
    admin: str = ""
    """The admin's display name ("" = this person, or not known)."""
    people: dict[str, str] = field(default_factory=dict)
    """Instance -> person, for everybody on this machine."""
    shares: dict[str, list[str]] = field(default_factory=dict)
    """Share point -> the *other* members (only where this instance is a member and the feature runs)."""
    on: set[str] = field(default_factory=set)
    """Areas in use."""
    presence: str = "off"  # off | on | paused
    lists: tuple[int, int] = (0, 0)  # own, shared
    workouts: bool = False
    """The weekly workout count goes to the partner."""
    vault: bool = False
    history_days: float = 7


@dataclass
class Row:
    key: str
    title: Text
    state: str
    others: Text
    stored: Text


NOTHING: Text = ("{p} sees nothing of this.", "{p} sieht davon nichts.")
UNUSED: Text = ("Not switched on.", "Nicht eingeschaltet.")


def _join(*parts: Text | None) -> Text:
    have = [p for p in parts if p is not None]
    return " ".join(p[0] for p in have), " ".join(p[1] for p in have)


def rows(f: Facts) -> list[Row]:
    out: list[Row] = []

    def add(key: str, title: Text, seen: Text | None, stored: Text, whole: bool = False) -> None:
        state = PRIVATE if seen is None else SHARED if whole else PARTLY
        if key not in f.on:
            state, seen, stored = OFF, None, UNUSED
        others = UNUSED if state == OFF else NOTHING if seen is None else seen
        out.append(Row(key, title, state, others, stored))

    s = f.shares
    add("chat", ("Chat and memory", "Chat und Gedächtnis"), None, (
        "Your chats, voice messages, memory notes and Claude's session logs lie there as normal, unencrypted files.",
        "Deine Chats, Sprachnachrichten, Merkzettel und die Sitzungsprotokolle von Claude liegen dort als normale, "
        "unverschlüsselte Dateien.",
    ))  # fmt: skip
    add("mail", ("Mail", "Mail"), None, (
        "Sender, subject and date of sorted mails, the summaries you opened, and the login to your mailbox. "
        "With that login the mailbox itself could be read.",
        "Absender, Betreff und Datum sortierter Mails, von dir geöffnete Zusammenfassungen und die Anmeldung für dein "
        "Postfach. Mit dieser Anmeldung ließe sich auch das Postfach selbst lesen.",
    ))  # fmt: skip
    cal = [
        ("In the shared meal plan {p} sees that an evening is busy or that you eat out, never which appointment.",
         "Im gemeinsamen Essensplan sieht {p}, dass ein Abend voll ist oder du auswärts isst, nie welcher Termin.")
        if "mealplan" in s else None,
        ("When you ask for a date night, {p} gets that evening as a question.",
         "Wenn du nach einem Date-Abend fragst, bekommt {p} diesen Abend als Frage.")
        if "us" in s else None,
    ]  # fmt: skip
    add("calendar", ("Calendar", "Kalender"),
        _join(("Not your appointments.", "Nicht deine Termine."), *cal) if any(cal) else None, (
        "The login to your calendar. With it all your appointments could be read.",
        "Die Anmeldung für deinen Kalender. Damit ließen sich alle deine Termine lesen.",
    ))  # fmt: skip
    pres: Text | None = None
    if "us" in s:
        pres = {
            "on": ("Home, away or on the way with a rough arrival time, because you switched it on. Never places.",
                   "Zu Hause, unterwegs oder auf dem Weg mit grober Ankunftszeit, weil du es eingeschaltet hast. "
                   "Nie Orte."),
            "paused": ("Only that you paused sharing.", "Nur, dass du das Teilen pausiert hast."),
        }.get(f.presence)  # fmt: skip
    car: Text | None = (
        ("Where the shared car is parked, also when you parked it.",
         "Wo das gemeinsame Auto steht, auch wenn du es geparkt hast.")
        if "car" in s else None
    )  # fmt: skip
    add("location", ("Location", "Standort"), _join(pres, car) if pres or car else None, (
        f"Your exact positions of the last {f.history_days:g} days and your saved places.",
        f"Deine genauen Positionen der letzten {f.history_days:g} Tage und deine gespeicherten Orte.",
    ))  # fmt: skip
    add("kitchen", ("Kitchen and shopping", "Küche und Einkauf"),
        ("Everything: shopping list, stock, recipes and who added what. {p} can change it too.",
         "Alles: Einkaufsliste, Vorräte, Rezepte und wer was eingetragen hat. {p} kann es auch ändern.")
        if "kitchen" in s else None,
        ("The whole kitchen.", "Die ganze Küche."), whole=True)  # fmt: skip
    ask: Text | None = (
        ("Only a dinner you ask about.", "Nur ein Abendessen, nach dem du fragst.")
        if "messages" in s
        else None
    )
    whole = "mealplan" in s
    add("mealplan", ("Meal plan", "Essensplan"),
        ("The whole week, and {p} can change it.", "Die ganze Woche, und {p} kann sie ändern.") if whole else ask,
        ("The whole plan.", "Der ganze Plan."), whole=whole)  # fmt: skip
    ledger = "expenses" in s
    add("money", ("Money and contracts", "Geld und Verträge"), _join(
        ("Every entry in the shared cash book, also what you entered only for yourself.",
         "Jeder Eintrag im gemeinsamen Kassenbuch, auch was du nur für dich eingetragen hast.") if ledger else None,
        ("All contracts with their documents.", "Alle Verträge mit ihren Dokumenten.") if "contracts" in s else None,
    ) if ledger or "contracts" in s else None, (
        "All expenses, receipts, contracts and, if you use them, your stock positions.",
        "Alle Ausgaben, Belege, Verträge und, falls du sie nutzt, deine Aktienpositionen.",
    ), whole=ledger)  # fmt: skip
    own, shared = f.lists
    add("lists", ("Lists", "Listen"),
        (f"{shared} shared list(s), with everything on them. Your other {own} only you.",
         f"{shared} geteilte Liste(n) mit allem darauf. Deine anderen {own} nur du.")
        if "us" in s and shared else None,
        ("All your lists, also the private ones.", "Alle deine Listen, auch die privaten."))  # fmt: skip
    add("messages", ("Messages to each other", "Nachrichten aneinander"),
        ("Only what you send to {p} through Jarvis.", "Nur, was du {p} über Jarvis schickst.")
        if "messages" in s else None,
        ("All messages between you.", "Alle Nachrichten zwischen euch."))  # fmt: skip
    add("us", ("Us", "Wir"),
        ("Shared dates, matches, notes you send, and answers once both have answered. Not your votes and not your "
         "surprises.",
         "Gemeinsame Termine, Treffer, Notizen, die du schickst, und Antworten, sobald beide geantwortet haben. Nicht "
         "deine Stimmen und nicht deine Überraschungen.")
        if "us" in s else None,
        ("Everything, also votes and surprises.", "Alles, auch Stimmen und Überraschungen."))  # fmt: skip
    add("health", ("Health and training", "Gesundheit und Training"),
        ("Only how many workouts you did this week, because you switched it on.",
         "Nur, wie viele Trainings du diese Woche hattest, weil du es eingeschaltet hast.")
        if f.workouts and "messages" in s else None,
        ("Your health values and workouts in full.", "Deine Gesundheitswerte und Trainings vollständig."),
        )  # fmt: skip
    vault: Text | None = (
        ("Exception: what is in the vault is encrypted on your phone. Of it only names and sizes can be seen.",
         "Ausnahme: Was im Tresor liegt, ist auf deinem Handy verschlüsselt. Davon sind nur Namen und Größen "
         "sichtbar.") if f.vault else None
    )  # fmt: skip
    add("files", ("Files", "Dateien"),
        ("Only documents of shared contracts.", "Nur Dokumente gemeinsamer Verträge.")
        if "contracts" in s else None,
        _join(("All your files, unencrypted.", "Alle deine Dateien, unverschlüsselt."), vault))  # fmt: skip
    return out


def notes(f: Facts) -> list[Text]:
    others = [n for i, n in f.people.items() if i != f.me]
    out: list[Text] = []
    if f.is_admin and others:
        out.append((
            "You run this computer. Whoever can log in to it can open the files of everybody who uses Jarvis here, so "
            "you could open {p}'s too. Jarvis cannot prevent that; only you can decide not to.",
            "Du betreibst diesen Computer. Wer sich dort anmelden kann, kann die Dateien von allen öffnen, die Jarvis "
            "hier nutzen, also könntest du auch die von {p} öffnen. Jarvis kann das nicht verhindern; nur du kannst es "
            "lassen.",
        ))  # fmt: skip
    elif f.is_admin:
        out.append((
            "Whoever can log in to the computer Jarvis runs on can open these files.",
            "Wer sich an dem Computer anmelden kann, auf dem Jarvis läuft, kann diese Dateien öffnen.",
        ))  # fmt: skip
    else:
        out.append((
            "{a} runs the computer your Jarvis lives on. Whoever can log in there can open your files, so {a} could "
            "read what is listed under \"on the computer\". Jarvis cannot prevent that; it is a matter of trust.",
            "{a} betreibt den Computer, auf dem dein Jarvis läuft. Wer sich dort anmelden kann, kann deine Dateien "
            "öffnen, also könnte {a} lesen, was unter \"auf dem Computer\" steht. Jarvis kann das nicht verhindern; das "
            "ist Vertrauenssache.",
        ))  # fmt: skip
    if others:
        who: Text = ("You see" if f.is_admin else "{a} sees", "Du siehst" if f.is_admin else "{a} sieht")
        out.append((
            f"{who[0]} in the admin pages only whether a Jarvis runs, error counts, costs and versions, never contents.",
            f"{who[1]} auf den Admin-Seiten nur, ob ein Jarvis läuft, Fehlerzahlen, Kosten und Versionen, nie Inhalte.",
        ))  # fmt: skip
    out.append((
        "What you ask Jarvis goes to Claude (Anthropic) to be answered"
        + (", over the account of the person who runs the computer." if others else "."),
        "Was du Jarvis fragst, geht zum Beantworten an Claude (Anthropic)"
        + (", über das Konto der Person, die den Computer betreibt." if others else "."),
    ))  # fmt: skip
    out.append((
        "Backups hold copies of the same data, so something you delete can still be in an older backup.",
        "Backups enthalten Kopien derselben Daten; Gelöschtes kann also noch in einem älteren Backup stehen.",
    ))  # fmt: skip
    return out


def page(f: Facts, lang: str = "en") -> dict[str, Any]:
    i = 1 if lang == "de" else 0
    others = [n for k, n in f.people.items() if k != f.me]
    partner = (" & " if i == 0 else " und ").join(others)
    p = partner or ("Nobody else" if i == 0 else "Sonst niemand")

    def text(t: Text) -> str:
        if not others and t == NOTHING:
            return ("Only you.", "Nur du.")[i]
        return t[i].replace("{p}", p).replace("{a}", f.admin or ("The admin", "Der Admin")[i])

    return {
        "partner": partner or None,
        "admin": f.admin or None,
        "you_are_admin": f.is_admin,
        "lang": ("en", "de")[i],
        "notes": [text(n) for n in notes(f)],
        "areas": [
            {"key": r.key, "title": r.title[i], "state": r.state, "others": text(r.others), "stored": text(r.stored)}
            for r in rows(f)
        ],
    }  # fmt: skip


SHARE_POINTS = ("kitchen", "mealplan", "expenses", "contracts", "us", "messages", "car")


def share_facts(settings: Any) -> tuple[str, dict[str, str], dict[str, list[str]]]:
    """(this instance, instance -> person, share point -> other members), as the instance started with them."""
    if not settings.instance.managed:
        return "me", {}, {}
    from ..instances.registry import load
    from ..instances.shared import members

    me = settings.base_dir.name
    try:
        people = {i.name: i.display_name for i in load()}
    except Exception:  # noqa: BLE001 - a broken registry must not stop the instance
        people = {}
    shares = {p: members(p) for p in SHARE_POINTS}
    return me, people, {p: [n for n in ns if n != me] for p, ns in shares.items() if me in ns and len(ns) > 1}


def collect(
    settings: Any, get: Callable[[str], Any], base: tuple[str, dict[str, str], dict[str, list[str]]]
) -> Facts:
    """The current facts; ``get(name)`` returns a running feature's service (None = off)."""
    me, people, shares = base
    inst = settings.instance

    def enabled(section: str) -> bool:
        return bool(getattr(getattr(settings, section, None), "enabled", False))

    def running(name: str) -> bool:
        return get(name) is not None

    f = Facts(me=me, is_admin=inst.role == "admin", admin=inst.admin_name, people=people)
    plan = get("mealplan")
    live = {
        "kitchen": running("kitchen"),
        "mealplan": plan is not None and plan.store.shared,
        "expenses": running("expenses"),
        "contracts": running("contracts"),
        "us": running("us"),
        "messages": running("messages"),
        "car": running("parking"),
    }
    f.shares = {p: ns for p, ns in shares.items() if live[p]}
    f.on = {"chat", "files"}
    if enabled("mail_listener") or running("mail_triage"):
        f.on.add("mail")
    for area in ("calendar", "kitchen", "mealplan", "lists", "messages", "us"):
        if running(area):
            f.on.add(area)
    if running("location") or "car" in f.shares:
        f.on.add("location")
    if running("expenses") or running("contracts"):
        f.on.add("money")
    if enabled("health") or running("workouts"):
        f.on.add("health")
    f.history_days = float(getattr(getattr(settings, "location", None), "history_days", 7))
    f.vault = running("vault")
    pres = getattr(get("us"), "presence", None)
    if pres is not None:
        api = pres.api()
        f.presence = "off" if not api["share"] else "paused" if api["me"]["paused"] else "on"
    if (lists := get("lists")) is not None:
        every = lists.all(False) + lists.all(True)
        f.lists = (sum(not x["shared"] for x in every), sum(bool(x["shared"]) for x in every))
    if (workouts := get("workouts")) is not None:
        f.workouts = bool(workouts.share_partner)
    return f
