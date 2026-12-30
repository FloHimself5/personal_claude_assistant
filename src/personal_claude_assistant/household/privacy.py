# ruff: noqa: E501
""" "Who sees what": per area what the other person sees, what lies on the computer (and is technically open to
whoever runs it) and what stays private. Built from what this instance is really running with (share points,
the person's own switches), so the page cannot promise more than the setup keeps. Texts in English and German."""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..util.db import read_only_uri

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
    lists: tuple[int, int] = (0, 0)  # own, shared
    workouts: bool = False
    """The weekly workout count goes to the partner."""
    vault: bool = False
    kiosk: bool = False
    """A shared display is paired with this Jarvis."""
    display: bool = False
    """There is a household instance: the display at home has a Jarvis of its own that belongs to nobody."""
    wall: str = ""
    """My to-dos on that display: "on", "off" (I switched it off), "" (it does not show mine)."""
    ring: str = ""
    """Whether that display may make my phone ring: "on", "off" (I switched it off), "" (it cannot)."""
    care: bool = False
    """Medication reminders run (a refill goes on the shopping list by its name)."""
    dormant: set[str] = field(default_factory=set)
    """Share points this instance belongs to although the feature is off here: what was entered earlier is still
    in the shared file."""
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
LEFT: Text = (
    "Part of this is switched off for you, but {p} can still see what you entered there before.",
    "Ein Teil davon ist bei dir ausgeschaltet, aber {p} kann weiter sehen, was du dort früher eingetragen hast.",
)


def _join(*parts: Text | None) -> Text:
    have = [p for p in parts if p is not None]
    return " ".join(p[0] for p in have), " ".join(p[1] for p in have)


def rows(f: Facts) -> list[Row]:
    """Every sentence here must stay true for the least flattering case; when in doubt it says more is seen."""
    out: list[Row] = []
    s = f.shares
    others = any(i != f.me for i in f.people)

    def add(
        key: str,
        title: Text,
        seen: Text | None,
        stored: Text,
        whole: bool = False,
        points: tuple[str, ...] = (),
    ) -> None:
        left = LEFT if f.dormant.intersection(points) else None
        if key not in f.on:
            whole, seen = False, None
            if left is None:
                out.append(Row(key, title, OFF, UNUSED, UNUSED))
                return
        seen = _join(seen, left) if seen or left else None
        state = PRIVATE if seen is None else SHARED if whole else PARTLY
        out.append(Row(key, title, state, seen or NOTHING, stored))

    add("chat", ("Chat and memory", "Chat und Gedächtnis"), None, (
        "Your chats, voice messages, memory notes and Claude's session logs lie there as normal, unencrypted files.",
        "Deine Chats, Sprachnachrichten, Merkzettel und die Sitzungsprotokolle von Claude liegen dort als normale, "
        "unverschlüsselte Dateien.",
    ))  # fmt: skip
    add("mail", ("Mail", "Mail"), None, (
        "Sender, subject and date of sorted mails, the summaries you opened, reply drafts Jarvis prepared, and the "
        "login to your mailbox. With that login the mailbox itself could be read.",
        "Absender, Betreff und Datum sortierter Mails, von dir geöffnete Zusammenfassungen, von Jarvis vorbereitete "
        "Antworten und die Anmeldung für dein Postfach. Mit dieser Anmeldung ließe sich auch das Postfach selbst lesen.",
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
        "The login to your calendar, or a copy of the appointments your phone sent. All your appointments could be "
        "read with it.",
        "Die Anmeldung für deinen Kalender oder eine Kopie der Termine, die dein Handy geschickt hat. Damit ließen sich "
        "alle deine Termine lesen.",
    ))  # fmt: skip
    add("todos", ("To-dos and reminders", "Aufgaben und Erinnerungen"), (
        ("Those the display at home shows or reads out, to anybody in the room (see there).",
         "Die, die das Display zu Hause zeigt oder vorliest, für jeden im Raum (siehe dort).")
        if f.kiosk or f.wall == "on" else None
    ), _join(("All your to-dos and reminders.", "Alle deine Aufgaben und Erinnerungen."), (
        "For the display, a small shared file with the titles and due dates of those it shows.",
        "Für das Display eine kleine gemeinsame Datei mit Titel und Fälligkeit derer, die es zeigt.",
    ) if f.wall == "on" else None))  # fmt: skip
    add("notes", ("Notes and journal", "Notizen und Tagebuch"), None, (
        "All your notes and journal lines, unencrypted.", "Alle deine Notizen und Tagebuchzeilen, unverschlüsselt.",
    ))  # fmt: skip
    add("ideas", ("Ideas", "Ideen"),
        ("Every idea, also those you wrote, with your name. {p} can change and delete them.",
         "Jede Idee, auch deine, mit deinem Namen. {p} kann sie ändern und löschen.") if "ideas" in s else None,
        ("All ideas.", "Alle Ideen."), whole=True, points=("ideas",))  # fmt: skip
    add("location", ("Location", "Standort"), None, (
        f"Your exact positions of the last {f.history_days:g} days, your saved places and where you parked.",
        f"Deine genauen Positionen der letzten {f.history_days:g} Tage, deine gespeicherten Orte und wo du geparkt "
        "hast.",
    ))  # fmt: skip
    add("kitchen", ("Kitchen and shopping", "Küche und Einkauf"),
        ("Everything: shopping list, stock, recipes, what was cooked or thrown away, what Jarvis fills in from your "
         "receipts, and who added what. {p} can change it too. A display at home shows the shopping list to anybody.",
         "Alles: Einkaufsliste, Vorräte, Rezepte, was gekocht oder weggeworfen wurde, was Jarvis aus deinen Kassenbons "
         "einträgt, und wer was eingetragen hat. {p} kann es auch ändern. Ein Display zu Hause zeigt die Einkaufsliste "
         "jedem.")
        if "kitchen" in s else None,
        ("The whole kitchen.", "Die ganze Küche."), whole=True, points=("kitchen",))  # fmt: skip
    ask: Text | None = (
        ("A dinner you ask about, and tonight's dinner when you put {p} down as the cook.",
         "Ein Abendessen, nach dem du fragst, und das heutige, wenn du {p} zum Kochen eingeteilt hast.")
        if "messages" in s
        else None
    )  # fmt: skip
    whole = "mealplan" in s
    add("mealplan", ("Meal plan", "Essensplan"),
        ("All weeks, also past ones: dinners, who cooks, when you eat out, and who planned what when you both planned "
         "an evening. {p} can change it.",
         "Alle Wochen, auch vergangene: Essen, wer kocht, wann ihr auswärts esst, und wer was geplant hat, wenn ihr "
         "beide einen Abend geplant habt. {p} kann es ändern.") if whole else ask,
        ("The whole plan.", "Der ganze Plan."), whole=whole)  # fmt: skip
    ledger = "expenses" in s
    add("money", ("Money and contracts", "Geld und Verträge"), _join(
        ("Every entry in the shared cash book, also what you entered only for yourself, with its receipts, and every "
         "later change to it. {p} gets a short note about entries that concern both.",
         "Jeder Eintrag im gemeinsamen Kassenbuch, auch was du nur für dich eingetragen hast, mit Belegen und jeder "
         "späteren Änderung. Über Einträge, die beide betreffen, bekommt {p} eine kurze Notiz.") if ledger else None,
        ("All contracts with their documents.", "Alle Verträge mit ihren Dokumenten.") if "contracts" in s else None,
    ) if ledger or "contracts" in s else None, (
        "All expenses, receipts, contracts and, if you use them, your stock positions.",
        "Alle Ausgaben, Belege, Verträge und, falls du sie nutzt, deine Aktienpositionen.",
    ), whole=ledger, points=("expenses", "contracts"))  # fmt: skip
    own, shared = f.lists
    add("lists", ("Lists", "Listen"),
        (f"{shared} shared list(s), with everything on them and who added or ticked it. Your other {own} only you.",
         f"{shared} geteilte Liste(n) mit allem darauf und wer was eingetragen oder abgehakt hat. Deine anderen {own} "
         "nur du.")
        if shared else None,
        ("All your lists, also the private ones.", "Alle deine Listen, auch die privaten."))  # fmt: skip
    add("messages", ("Messages to each other", "Nachrichten aneinander"),
        ("What you send to {p} through Jarvis, when you have read a message from {p}, and short lines your Jarvis sends "
         "for things you use: a question about dinner or a date, a to-do for {p}, your workout count if you share it.",
         "Was du {p} über Jarvis schickst, wann du eine Nachricht von {p} gelesen hast, und kurze Zeilen, die dein "
         "Jarvis für Dinge schickt, die du benutzt: eine Frage zum Essen oder zu einem Date, eine Aufgabe für {p}, deine "
         "Trainingszahl, wenn du sie teilst.")
        if "messages" in s else None,
        ("All messages between you.", "Alle Nachrichten zwischen euch."), points=("messages",))  # fmt: skip
    add("us", ("Us", "Wir"),
        ("Dates you share, your ideas for the list of things to do together, matches (then you both said yes), "
         "interests you propose to share, thanks you send, how often you want questions, and answers once both have "
         "answered. Not your single votes and not your surprises.",
         "Termine, die du teilst, deine Ideen für die gemeinsame Liste, Treffer (dann habt ihr beide Ja gesagt), "
         "Interessen, die du zum Teilen vorschlägst, Dank, den du schickst, wie oft du Fragen möchtest, und Antworten, "
         "sobald beide geantwortet haben. Nicht deine einzelnen Stimmen und nicht deine Überraschungen.")
        if "us" in s else None,
        ("Everything, also votes and surprises.", "Alles, auch Stimmen und Überraschungen."), points=("us",))  # fmt: skip
    add("jokes", ("Inside jokes", "Insider-Witze"),
        ("Every saved joke, and a note when you add one.", "Jeder gespeicherte Witz, und eine Notiz, wenn du einen "
         "einträgst.") if "jokes" in s else None,
        ("All jokes.", "Alle Witze."), whole=True, points=("jokes",))  # fmt: skip
    add("health", ("Health and training", "Gesundheit und Training"), _join(
        ("How many workouts you did this week, because you switched it on.",
         "Wie viele Trainings du diese Woche hattest, weil du es eingeschaltet hast.")
        if f.workouts and "messages" in s else None,
        ("When a medicine you track runs low, Jarvis puts it on the shared shopping list by its name.",
         "Wenn ein Medikament, das Jarvis für dich verfolgt, knapp wird, steht es mit Namen auf der gemeinsamen "
         "Einkaufsliste.") if f.care and "kitchen" in s else None,
        ) if (f.workouts and "messages" in s) or (f.care and "kitchen" in s) else None,
        ("Your health values, medicines and workouts in full.",
         "Deine Gesundheitswerte, Medikamente und Trainings vollständig."),
        )  # fmt: skip
    vault: Text | None = (
        ("Exception: what is in the vault is encrypted on your phone. Of it only names, sizes and dates can be seen; "
         "names you hid are encrypted too.",
         "Ausnahme: Was im Tresor liegt, ist auf deinem Handy verschlüsselt. Davon sind nur Namen, Größen und Daten "
         "sichtbar; versteckte Namen sind auch verschlüsselt.") if f.vault else None
    )  # fmt: skip
    add("files", ("Files", "Dateien"),
        ("Only documents of shared contracts and receipts in the shared cash book.",
         "Nur Dokumente gemeinsamer Verträge und Belege im gemeinsamen Kassenbuch.")
        if "contracts" in s or ledger else None,
        _join(("All your files, unencrypted.", "Alle deine Dateien, unverschlüsselt."), vault))  # fmt: skip
    add("home", ("Lights and plugs", "Licht und Steckdosen"),
        ("They belong to the home: {p} can see what is on, and can notice when your Jarvis switches something because "
         "you come or leave.",
         "Sie gehören zur Wohnung: {p} kann sehen, was an ist, und kann merken, wenn dein Jarvis etwas schaltet, weil "
         "du kommst oder gehst.") if others else None,
        ("The key to the lights and, if you use plugs, their power use over time.",
         "Der Schlüssel für das Licht und, falls du Steckdosen nutzt, deren Verbrauch über die Zeit."),
        whole="home" in s)  # fmt: skip
    out.append(_display(f))
    return out


DISPLAY: Text = ("Display at home", "Display zu Hause")
_DUE: Text = (
    '(not mail, not what Jarvis added itself, no bills, not the project "private")',
    '(nicht aus Mails, nicht was Jarvis selbst angelegt hat, keine Rechnungen, nicht das Projekt "privat")',
)
_LINE: Text = (
    "Its quiet line names a running timer, a late train, lamps left on at night and the weather.",
    "Die ruhige Zeile nennt einen laufenden Timer, einen verspäteten Zug, nachts angelassene Lampen und das Wetter.",
)
_ROOM: Text = (
    "Anybody in the room, also visitors, sees and controls the shopping list, lights, plugs and room pictures, and "
    "sees weather and departures.",
    "Jeder im Raum, auch Besuch, sieht und bedient Einkaufsliste, Licht, Steckdosen und Raumbilder und sieht Wetter "
    "und Abfahrten.",
)
_OWN: Text = (
    f"It also shows your to-dos that are due {_DUE[0]}, and reads them out when asked. It never shows calendar, mail, "
    "money, health or your chats.",
    f"Es zeigt auch deine fälligen Aufgaben {_DUE[1]} und liest sie auf Nachfrage vor. Kalender, Mail, Geld, "
    "Gesundheit und deine Chats zeigt es nie.",
)
_NOBODY: Text = (
    "The display has a Jarvis of its own that belongs to nobody: it has no access to your calendar, mail, money, "
    "health, notes, location or chats.",
    "Das Display hat einen eigenen Jarvis, der niemandem gehört: Er hat keinen Zugang zu deinem Kalender, deiner Mail, "
    "deinem Geld, deiner Gesundheit, deinen Notizen, deinem Standort oder deinen Chats.",
)
_WALL: dict[str, Text] = {
    "on": (
        f"Your Jarvis gives it your to-dos that are due {_DUE[0]}: a short title, the date and that it is yours. It "
        "shows them with your initial and says them with your name when anybody asks; then they also go to Claude. You "
        "can switch this off for yourself.",
        f"Dein Jarvis gibt ihm deine fälligen Aufgaben {_DUE[1]}: einen kurzen Titel, das Datum und dass sie deine "
        "sind. Es zeigt sie mit deinem Buchstaben und nennt sie mit deinem Namen, wenn jemand fragt; dann gehen sie "
        "auch an Claude. Du kannst das für dich ausschalten.",
    ),
    "off": (
        "It shows none of your to-dos, because you switched that off.",
        "Es zeigt keine deiner Aufgaben, weil du das ausgeschaltet hast.",
    ),
    "": ("It shows none of your to-dos.", "Es zeigt keine deiner Aufgaben."),
}
_RING: dict[str, Text | None] = {
    "on": (
        "Anybody at the display can ask your Jarvis to make your phone ring, if the app allows others to do so, at most 6 "
        "times an hour. The display learns only whether it is called, rings, was stopped, may not or cannot ring now, and, "
        "when it is not reachable, when it was last seen; asked in the chat there, these words can also go to Claude. It never learns "
        "where the phone is. Your phone shows that the display asked. You can switch this off for yourself.",
        "Jeder am Display kann deinen Jarvis bitten, dein Handy klingeln zu lassen, wenn die App das anderen erlaubt, "
        "höchstens 6 Mal pro Stunde. Das Display erfährt nur, ob es gerufen wird, klingelt, gestoppt wurde, nicht darf oder "
        "gerade nicht kann, und, wenn es nicht erreichbar ist, wann es zuletzt gesehen wurde; auf eine gesprochene Frage "
        "können diese Worte auch an Claude gehen. Wo das Handy ist, erfährt es nie. Dein Handy zeigt, dass das Display "
        "gefragt hat. Du kannst das für dich ausschalten.",
    ),
    "off": (
        "It cannot make your phone ring, because you switched that off.",
        "Es kann dein Handy nicht klingeln lassen, weil du das ausgeschaltet hast.",
    ),
    "": None,
}


def _display(f: Facts) -> Row:
    """The display may run on a person's own Jarvis (`kiosk`), on the household's (`display`), or both."""
    if not (f.kiosk or f.display):
        return Row("kiosk", DISPLAY, OFF, UNUSED, UNUSED)
    own: Text | None = None
    if f.kiosk:
        paired: Text = (
            "A display is paired with your own Jarvis. ",
            "Ein Display ist mit deinem eigenen Jarvis verbunden. ",
        )
        own = (paired[0] + _OWN[0], paired[1] + _OWN[1]) if f.display else _OWN
    neutral = _join(_NOBODY, _WALL[f.wall], _RING[f.ring]) if f.display else None
    return Row(
        "kiosk",
        DISPLAY,
        PARTLY,
        _join(_ROOM, _LINE, neutral, own),
        _join(
            (
                "What is said to the display, as its own chat.",
                "Was zu dem Display gesagt wird, als eigener Chat.",
            ),
            ("It does not lie with your data.", "Er liegt nicht bei deinen Daten.") if not f.kiosk else None,
        ),
    )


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
            f"{who[0]} in the admin pages for every Jarvis here: whether it runs, versions, costs, how much it is used, "
            "which functions and services are on, which part had errors, and which automatic actions and jobs ran and "
            "when, except the ones that run because somebody comes home or leaves. Never what is "
            "in chats, mails, notes or files. The admin can also switch functions on and off.",
            f"{who[1]} auf den Admin-Seiten für jeden Jarvis hier: ob er läuft, Versionen, Kosten, wie viel er benutzt "
            "wird, welche Funktionen und Dienste an sind, welcher Teil Fehler hatte und welche automatischen Aktionen und "
            "Aufträge wann liefen, außer denen, die laufen, weil jemand heimkommt oder geht. Nie, was in Chats, Mails, Notizen oder Dateien steht. Der Admin kann auch Funktionen "
            "an- und ausschalten.",
        ))  # fmt: skip
    out.append((
        "On your phone the app keeps copies for times without a connection (among others the last chat messages, the "
        "briefing, lists, notes, kitchen, money, contracts and health) and the changes it has not sent yet. The phone's lock protects them; the app does not encrypt "
        "them again. Mails from the mail page are not kept there, except a reply you changed and did not send: it is "
        "encrypted until you send or discard it.",
        "Auf deinem Handy hält die App Kopien für Zeiten ohne Verbindung (unter anderem letzte Chat-Nachrichten, das "
        "Briefing, Listen, Notizen, Küche, Geld, Verträge und Gesundheit) und Änderungen, die sie noch nicht geschickt hat. Die Sperre des Handys schützt sie; "
        "die App verschlüsselt sie nicht noch einmal. Mails von der Mail-Seite liegen nicht dort, außer einer Antwort, "
        "die du geändert und nicht geschickt hast: Sie ist verschlüsselt, bis du sie schickst oder verwirfst.",
    ))  # fmt: skip
    if others:
        out.append((
            "What you change without a connection is sent later, also when the app is closed. In shared areas {p} sees "
            "it from then on.",
            "Was du ohne Verbindung änderst, wird später geschickt, auch wenn die App zu ist. In gemeinsamen Bereichen "
            "sieht {p} es ab dann.",
        ))  # fmt: skip
    out.append((
        "What you ask Jarvis, what it looks up to answer, and what it writes by itself (like briefings and summaries) "
        "goes to Claude (Anthropic)"
        + (", normally over the account of the person who runs the computer." if others else ".")
        + " Some functions ask other services, for example for weather or routes.",
        "Was du Jarvis fragst, was er zum Antworten nachschlägt und was er von selbst schreibt (etwa Briefings und "
        "Zusammenfassungen), geht an Claude (Anthropic)"
        + (", normalerweise über das Konto der Person, die den Computer betreibt." if others else ".")
        + " Manche Funktionen fragen andere Dienste, zum Beispiel für Wetter oder Wege.",
    ))  # fmt: skip
    out.append((
        "Backups hold copies of the same data, so something you delete can still be in an older backup."
        + (" Everybody's backup also holds the shared areas." if others else "")
        + " If it is set up, an encrypted copy also lies outside this computer.",
        "Backups enthalten Kopien derselben Daten; Gelöschtes kann also noch in einem älteren Backup stehen."
        + (" Jedes Backup enthält auch die gemeinsamen Bereiche." if others else "")
        + " Falls eingerichtet, liegt eine verschlüsselte Kopie auch außerhalb dieses Computers.",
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


SHARE_POINTS = (
    "kitchen",
    "mealplan",
    "expenses",
    "contracts",
    "us",
    "messages",
    "home",
    "ideas",
    "jokes",
)


def share_facts(settings: Any) -> tuple[str, dict[str, str], dict[str, list[str]]]:
    """(this instance, instance -> person, share point -> other members), as the instance started with them."""
    if not settings.instance.managed:
        return "me", {}, {}
    from ..instances.registry import load_people
    from ..instances.shared import members

    me = settings.base_dir.name
    try:
        people = {i.name: i.display_name for i in load_people()}
    except Exception:  # noqa: BLE001 - a broken registry must not stop the instance
        people = {}
    # the household's instance is nobody who could see something (see `has_household` for the display)
    shares = {p: [n for n in members(p) if n in people or not people] for p in SHARE_POINTS}
    return me, people, {p: [n for n in ns if n != me] for p, ns in shares.items() if me in ns and len(ns) > 1}


def has_household(settings: Any) -> bool:
    """Whether a household instance exists on this machine; not readable counts as yes."""
    if not settings.instance.managed:
        return False
    from ..instances.registry import load

    try:
        return any(i.household for i in load())
    except Exception:  # noqa: BLE001
        return True


def has_kiosk(settings: Any) -> bool:
    """Whether a shared display is paired with this instance; not readable counts as yes."""
    data = getattr(settings, "data_dir", None)
    if data is None or not (db := Path(data) / "app.db").is_file():
        return False
    try:
        con = sqlite3.connect(read_only_uri(db), uri=True, timeout=2)
        try:
            sql = "SELECT 1 FROM app_devices WHERE role='kiosk' AND revoked IS NULL LIMIT 1"
            return con.execute(sql).fetchone() is not None
        finally:
            con.close()
    except sqlite3.Error:
        return True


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
        "home": running("smarthome") or running("plugs"),
        "ideas": running("ideas"),
        "jokes": running("jokes"),
    }
    f.shares = {p: ns for p, ns in shares.items() if live[p]}
    # an own plan next to a registered share is not dormant: nothing of it was ever written to the shared file here
    f.dormant = {p for p in shares if not live[p] and p not in ("mealplan", "home")}
    f.on = {"chat", "files"}
    if enabled("mail_listener") or running("mail_triage"):
        f.on.add("mail")
    for area in (
        "calendar",
        "todos",
        "notes",
        "ideas",
        "kitchen",
        "mealplan",
        "lists",
        "messages",
        "us",
        "jokes",
    ):
        if running(area):
            f.on.add(area)
    if running("location") or running("parking"):
        f.on.add("location")
    if running("expenses") or running("contracts"):
        f.on.add("money")
    if enabled("health") or running("health") or running("workouts") or running("routines_care"):
        f.on.add("health")
    if running("smarthome") or running("plugs"):
        f.on.add("home")
    f.care = running("routines_care")
    f.kiosk = has_kiosk(settings)
    f.display = has_household(settings)
    if (pub := get("wall_todos")) is not None and pub.available:
        f.wall = "on" if pub.show else "off"
    if (ring := get("kiosk_ring")) is not None and ring.available:
        f.ring = "on" if ring.allow else "off"
    f.history_days = float(getattr(getattr(settings, "location", None), "history_days", 7))
    f.vault = running("vault")
    if (lists := get("lists")) is not None:
        every = lists.all(False) + lists.all(True)
        f.lists = (sum(not x["shared"] for x in every), sum(bool(x["shared"]) for x in every))
    if (workouts := get("workouts")) is not None:
        f.workouts = bool(workouts.share_partner)
    return f
