"""What Jarvis says: one short, dry line, also fine when spoken."""

from __future__ import annotations

import random

LINES: dict[str, dict[str, tuple[str, ...]]] = {
    "en": {
        "start": (
            "Very well. I shall look the other way.",
            "As you wish. Kindly mind the furniture.",
            "Commencing merriment, against my better judgement.",
            "Certainly. I trust the neighbours were invited.",
        ),
        "more": (
            "A little longer, then.",
            "Still going. My compliments on your stamina.",
            "An encore. How festive.",
        ),
        "stop": (
            "Order is restored.",
            "The party is over. I shall fetch the broom.",
            "Thank you. Peace at last.",
        ),
        "idle": (
            "There is no party. I would have noticed.",
            "Nothing to stop. All is perfectly dignified.",
        ),
        "limit": (
            "Enough parties for one hour. Even the lights need a rest.",
            "I must decline: the hour's supply of parties is used up.",
        ),
        "silent": (
            "The lights are not answering. No party without guests.",
            "I would, but the plug does not reply.",
        ),
        "busy": ("One moment, I am still tidying up from the last one.",),
        "failed": ("I am afraid the party did not start.",),
    },
    "de": {
        "start": (
            "Sehr wohl. Ich sehe dezent zur Seite.",
            "Wie Sie wünschen. Bitte Rücksicht auf die Möbel.",
            "Ausgelassenheit wird eingeleitet, wider besseres Wissen.",
            "Gewiss. Ich nehme an, die Nachbarn sind eingeladen.",
        ),
        "more": (
            "Nun gut, noch ein wenig länger.",
            "Es läuft noch. Meine Hochachtung für die Ausdauer.",
            "Eine Zugabe. Wie festlich.",
        ),
        "stop": (
            "Die Ordnung ist wiederhergestellt.",
            "Die Party ist vorbei. Ich hole den Besen.",
            "Danke. Endlich Ruhe.",
        ),
        "idle": (
            "Hier läuft keine Party. Das wäre mir aufgefallen.",
            "Es gibt nichts zu beenden. Alles höchst gesittet.",
        ),
        "limit": (
            "Genug Partys für eine Stunde. Auch Lichter brauchen Ruhe.",
            "Bedaure, das Partykontingent dieser Stunde ist erschöpft.",
        ),
        "silent": (
            "Die Lichter antworten nicht. Ohne Gäste keine Party.",
            "Gern, aber die Steckdose meldet sich nicht.",
        ),
        "busy": ("Einen Moment, ich räume noch von der letzten auf.",),
        "failed": ("Die Party wollte leider nicht beginnen.",),
    },
}


def line(key: str, lang: str) -> str:
    return random.choice(LINES.get(lang, LINES["en"])[key])
