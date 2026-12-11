# ruff: noqa: E501
"""Categories from the description (E03): local keyword rules, user rules first. No model involved; an unknown
description is "other" and the caller may ask the model to pick one (``is_sure`` False)."""

from __future__ import annotations

import re

CATEGORIES = (
    "groceries", "restaurant", "home", "transport", "trip", "gifts", "health", "fun", "going_out", "shopping", "other"
)  # fmt: skip

RULES: dict[str, tuple[str, ...]] = {
    "groceries": (
        "grocer",
        "supermarket",
        "supermarkt",
        "einkauf",
        "lebensmittel",
        "aldi",
        "lidl",
        "rewe",
        "edeka",
        "penny",
        "netto",
        "kaufland",
        "dm",
        "rossmann",
        "bakery",
        "baecker",
        "bäcker",
        "milk",
        "milch",
        "bread",
        "brot",
        "vegetable",
        "gemüse",
        "gemuese",
        "fruit",
        "obst",
        "fleisch",
        "meat",
        "cheese",
        "käse",
        "kaese",
        "food",
        "essen einkaufen",
        "market",
        "markt",
        "kitchen",
        "snacks",
    ),
    "restaurant": (
        "restaurant",
        "dinner",
        "lunch",
        "breakfast",
        "brunch",
        "abendessen",
        "mittagessen",
        "frühstück",
        "fruehstueck",
        "cafe",
        "café",
        "coffee",
        "kaffee",
        "pizza",
        "burger",
        "sushi",
        "döner",
        "doener",
        "takeaway",
        "lieferando",
        "bar",
        "drinks",
        "beer",
        "bier",
        "wine bar",
        "eis",
        "ice cream",
        "kebab",
    ),
    "home": (
        "rent",
        "miete",
        "electricity",
        "strom",
        "gas",
        "water",
        "wasser",
        "internet",
        "wifi",
        "furniture",
        "möbel",
        "moebel",
        "ikea",
        "cleaning",
        "putz",
        "household",
        "haushalt",
        "repair",
        "reparatur",
        "hardware",
        "baumarkt",
        "obi",
        "hornbach",
        "nebenkosten",
        "utilities",
        "rundfunk",
        "insurance",
        "versicherung",
        "laundry",
        "waschmittel",
        "toilet",
        "klopapier",
    ),
    "transport": (
        "train",
        "zug",
        "bahn",
        "ticket",
        "bus",
        "tram",
        "taxi",
        "uber",
        "fuel",
        "petrol",
        "benzin",
        "diesel",
        "tanken",
        "parking",
        "parken",
        "toll",
        "maut",
        "flight",
        "flug",
        "ride",
        "fahrt",
        "car",
        "auto",
        "bike",
        "fahrrad",
        "deutschlandticket",
        "metro",
        "ferry",
        "fähre",
    ),
    "trip": ("hotel", "hostel", "airbnb", "booking", "trip", "reise", "holiday", "urlaub", "camping", "visa"),
    "gifts": ("gift", "present", "geschenk", "flowers", "blumen", "birthday", "geburtstag", "card"),
    "health": (
        "pharmacy",
        "apotheke",
        "doctor",
        "arzt",
        "medicine",
        "medikament",
        "dentist",
        "zahnarzt",
        "health",
        "gesundheit",
        "therapy",
        "optician",
        "optiker",
    ),
    "going_out": (
        "bar",
        "kneipe",
        "pub",
        "club",
        "cocktail",
        "drinks",
        "ausgehen",
        "going out",
        "party",
    ),
    "fun": (
        "cinema",
        "kino",
        "movie",
        "film",
        "concert",
        "konzert",
        "game",
        "spiel",
        "netflix",
        "spotify",
        "museum",
        "party",
        "club",
        "theater",
        "theatre",
        "festival",
        "gym",
        "sport",
        "book",
        "buch",
        "hobby",
        "subscription",
        "abo",
    ),
}
EXTRA_RULES: dict[str, tuple[str, ...]] = {
    "groceries": (
        "getränke", "getraenke", "drinks markt", "metzger", "fleischerei", "wochenmarkt", "hofladen", "tegut",
        "denn's", "alnatura", "biomarkt", "bio markt", "marktkauf", "globus", "famila", "nahkauf",         "migros", "coop", "carrefour", "tesco", "trader", "whole foods", "supermarket", "grocery", "groceries",
        "lebensmittel", "gemüse", "kartoffeln", "nudeln", "pasta", "eier", "butter", "joghurt", "wasser kasten",
        "tafel", "kiosk", "späti", "spaeti", "backshop", "brötchen", "broetchen", "semmel", "kuchen",
    ),
    "restaurant": (
        "mensa", "imbiss", "bistro", "kneipe", "pub", "cocktail", "cocktails", "bierhaus", "biergarten", "gaststätte",
        "gaststaette", "wirtshaus", "trattoria", "pizzeria", "ramen", "thai", "indisch", "chinese", "vietnam",
        "mcdonald", "mcdonalds", "burger king", "kfc", "subway", "starbucks", "bubble tea", "eiscafe", "eisdiele",
        "snack", "mittag", "abendbrot", "essen gehen", "essen gegangen", "streetfood", "street food", "falafel",
        "currywurst", "tapas", "wolt", "uber eats", "foodora", "delivery", "to go", "ausgehen",
    ),
    "home": (
        "telefon", "handy", "mobilfunk", "vodafone", "telekom", "o2", "1&1", "dsl", "gez", "beitragsservice",
        "stadtwerke", "heizung", "heizkosten", "müll", "muell", "hausrat", "matratze", "bett", "lampe", "regal",
        "stuhl", "sofa", "vorhang", "teppich", "glühbirne", "gluehbirne", "batterien", "werkzeug",
        "farbe", "schrauben", "dübel", "kaution", "hausratversicherung", "haftpflicht", "kitchenware", "küche",
        "putzmittel", "spülmittel", "spuelmittel", "müllbeutel", "schlüssel", "schluessel", "handwerker",
        "maintenance", "furnish", "mortgage", "darlehen",
    ),
    "transport": (
        "db", "flixbus", "flixtrain", "sixt", "europcar", "carsharing", "car sharing", "share now", "miles",
        "bolt", "shell", "aral", "esso", "tankstelle", "bvg", "vrr", "rmv", "mvv",
        "hvv", "ticket", "monatskarte", "jahreskarte", "bahncard", "autobahn", "werkstatt", "tüv", "tuev", "reifen",
        "kfz", "inspektion", "mietwagen", "rental car", "scooter", "e-roller", "roller", "ice", "regio", "ryanair",
        "lufthansa", "easyjet", "eurowings", "vignette", "gas station", "fuel",
    ),
    "trip": (
        "unterkunft", "ferienwohnung", "ferienhaus", "pension", "jugendherberge", "resort", "lodge", "bnb", "b&b",
        "check-in", "city tax", "kurtaxe", "touristensteuer", "ausflug", "tour", "excursion", "reisekasse", "mietauto",
        "campingplatz", "stellplatz", "skipass", "ski pass", "liftkarte", "hotelzimmer", "reiseversicherung",
    ),
    "gifts": ("geschenke", "mitbringsel", "souvenir", "gutschein", "voucher", "hochzeit", "wedding", "spende", "donation"),
    "health": (
        "arztbesuch", "praxis", "zuzahlung", "rezept", "krankenkasse", "physio", "massage", "brille", "kontaktlinsen",
        "zahn", "tierarzt", "vet", "ibuprofen", "vitamine", "supplement", "impfung", "covid",
        "krankenhaus", "hospital", "friseur", "haircut", "barber", "kosmetik",
    ),
    "fun": (
        "steam", "playstation", "xbox", "nintendo", "disney", "prime video", "amazon prime", "youtube", "hbo",
        "dazn", "audible", "kindle", "bowling", "billard", "minigolf", "escape room", "zoo", "freizeitpark",
        "schwimmbad", "therme", "sauna", "fitnessstudio", "fitness", "yoga", "kletter", "tickets", "eintritt",
        "oper", "comedy", "ausstellung", "exhibition", "brettspiel", "puzzle", "lego", "bücher", "buecher",
        "magazin", "zeitschrift", "abonnement", "mitgliedschaft", "membership", "verein",
    ),
    "shopping": (
        "amazon", "zalando", "ebay", "otto", "h&m", "zara", "uniqlo", "primark", "c&a", "decathlon", "mediamarkt",
        "media markt", "saturn", "kleidung", "klamotten", "schuhe", "hose", "jacke", "pullover", "shirt",
        "mantel", "tasche", "rucksack", "clothes", "shoes", "jacket", "elektronik", "electronics", "kabel", "ladegerät",
        "laptop", "kopfhörer", "headphones", "smartphone", "tablet", "shopping", "online bestellung", "bestellung",
        "paket", "geschäft", "kaufhaus", "galeria", "tk maxx", "tedi", "flying tiger", "müller",
        "mueller", "thalia", "buchhandlung", "schreibwaren", "uhr", "schmuck", "sonnenbrille",
    ),
}  # fmt: skip
for _cat, _keys in EXTRA_RULES.items():
    RULES[_cat] = RULES.get(_cat, ()) + _keys

"""Prefix match on lower-cased words (so "groceries" matches "grocer", "Einkäufe" matches "einkauf")."""

_WORD = re.compile(r"[\w'äöüß]+", re.IGNORECASE)


def _words(text: str) -> list[str]:
    return [w.casefold() for w in _WORD.findall(text)]


def categorize(
    description: str,
    user_rules: dict[str, list[str]] | None = None,
    extra_words: dict[str, str] | None = None,
) -> tuple[str, bool]:
    """(category, sure). ``user_rules``: category -> words (checked first, prefix match); ``extra_words``:
    word -> category (e.g. kitchen product categories). Unknown: ("other", False)."""
    words = _words(description)
    for cat, keys in (user_rules or {}).items():
        for k in keys:
            if any(w.startswith(k.casefold()) for w in words):
                return cat, True
    for w in words:
        if extra_words and w in extra_words:
            return extra_words[w], True
    for cat, keys in RULES.items():
        for k in keys:
            if not re.fullmatch(r"[\w'äöüß]+", k):
                if k in description.casefold():
                    return cat, True
            elif any(w == k or (len(k) >= 4 and w.startswith(k)) for w in words):
                return cat, True
    return "other", False


WEAK = ("", "other", "uncategorized", "uncategorised", "sonstiges", "sonstige", "misc")


def is_weak(category: str) -> bool:
    return category.strip().casefold() in WEAK


def suggest(description: str, user_rules: dict[str, list[str]] | None = None) -> str | None:
    """A confident category for the description, else None (never "other")."""
    cat, sure = categorize(description, user_rules)
    return cat if sure and cat != "other" else None
