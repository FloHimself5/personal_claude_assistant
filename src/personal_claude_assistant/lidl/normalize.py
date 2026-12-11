"""Receipt line -> clean product name + category guess. Local rules only, no model call.

Extend by adding rows: `ABBREV` (regex -> replacement, applied first), `DROP` (brand / origin / filler words),
`CATEGORIES` (category -> keywords, matched as substrings of the lowercased name; first category wins, so
specific ones come first)."""

# ruff: noqa: E501
from __future__ import annotations

import re
from dataclasses import dataclass

FOOD = (
    "dairy",
    "eggs",
    "meat",
    "fish",
    "vegetables",
    "fruit",
    "bakery",
    "pantry",
    "frozen",
    "sweets",
    "meals",
)
DRINKS = ("drinks",)
NONFOOD = ("household", "hygiene", "toys")
CATEGORIES_ALL = (*FOOD, *DRINKS, *NONFOOD)

ABBREV: list[tuple[str, str]] = [
    (r"\bh-?milch\b", "Milch"),
    (r"\bfrischk\.?(?=\W|$)", "Frischkäse"),
    (r"\bdel(?:ikat)?\.\s*", "Delikatess "),
    (r"\bgelderl\.?(?=\W|$)", "Gelderländer"),
    (r"\bkochhinterschin\.?", "Kochhinterschinken"),
    (r"\bhinterschin\.?", "Hinterschinken"),
    (r"\bkaesek?\b", "Käse"),
    (r"\bmozza\.?\s*gerieb\.?", "Mozzarella gerieben "),
    (r"\bmozza\.?(?=\W|$)", "Mozzarella"),
    (r"\bmozzar\.?(?=\W|$)", "Mozzarella"),
    (r"\bgerieb\.?(?=\W|$)", "gerieben"),
    (r"\bgetrock\.?(?=\W|$)", "getrocknet"),
    (r"\bhirtenk\.?(?=\W|$)", "Hirtenkäse"),
    (r"\bwinterapf\.?(?=\W|$)", "Winterapfel"),
    (r"\bjoghurt?\b", "Joghurt"),
    (r"\bkartoff\.?(?=\W|$)", "Kartoffeln"),
    (r"\bgem\.?(?=\W|$)", "Gemüse"),
    (r"\btk-?", "TK "),
    (r"\bvollk\.?(?=\W|$)", "Vollkorn"),
    (r"\bschoko\.?(?=\W|$)", "Schokolade"),
    (r"\bmilchschnitt\b", "Milchschnitte"),
    (r"\bvollm\.?(?=\W|$)", "Vollmilch"),
    (r"\bfrischm\.?(?=\W|$)", "Frischmilch"),
    (r"\bbrötch\.?(?=\W|$)", "Brötchen"),
    (r"\bk[äa]se\s*aufschn\.?(?=\W|$)", "Käse Aufschnitt"),
    (r"\bgurk\.?(?=\W|$)", "Gurke"),
    (r"\btomat\.?(?=\W|$)", "Tomaten"),
    (r"\bpaprik\.?(?=\W|$)", "Paprika"),
    (r"\bzwieb\.?(?=\W|$)", "Zwiebeln"),
    (r"\bchamp\.?(?=\W|$)", "Champignons"),
    (r"\bnat\.?(?=\W|$)", "Natur"),
]
DROP = {
    "bio", "bioland", "naturland", "demeter", "norweg", "deutsch", "deutsche", "regional", "italien",
    "spanien", "mild", "fein", "classic", "original", "extra", "frisch", "frische", "eur", "stk",
    "kg", "g", "ml", "l", "er", "okt", "jan", "feb", "mrz", "apr", "mai", "jun", "jul", "aug", "sep",
    "nov", "dez", "kl", "klasse", "m", "xl", "mini", "xxl", "ca", "und", "mit", "ohne", "von", "st",
    "btl", "pck", "pk", "x", "beutel", "becher", "flasche",
}  # fmt: skip
SMALL = {"und", "mit", "ohne", "von", "in", "im", "aus", "gerieben", "getrocknet", "gemahlen"}

CATEGORIES: list[tuple[str, tuple[str, ...]]] = [
    ("household", ("spülmittel", "waschmittel", "toilettenpapier", "küchenrolle", "müllbeutel", "spülmaschine",
                   "taschentuch", "alufolie", "backpapier", "gefrierbeutel", "batterie", "kerze", "putz",
                   "reiniger", "schwamm", "serviette", "frischhaltefolie", "folienroll", "wc rein", "wc-rein",
                   "teller ", "schleife", "geschenkband", "amaryllis", "standmixer", "mixer ", "vakuumierer",
                   "löffelwaage", "küchenwaage")),
    ("hygiene", ("zahn", "shampoo", "duschgel", "seife", "deo", "creme", "rasier", "binden", "tampon",
                 "windel", "wattepad", "haarspray", "spülung", "wattestäb")),
    ("toys", ("spielzeug", "puzzle", "lego", "spiel ", "kuscheltier", "malbuch", "buntstift", "ladegerät",
              "socken", "t-shirt", "kabel", "glühbirne", "blumentopf", "pflanze")),
    ("frozen", ("tk ", "tiefkühl", "pizza", "pommes", "rahmspinat", "eiscreme", "speiseeis", "fischstäbchen")),
    ("meals", ("bowl", "fertiggericht", "lasagne")),
    ("sweets", ("lebkuchen", "spekulatius", "zimtstern", "schokolade", "praline", "keks", "gummibär", "bonbon", "chips", "riegel", "milchschnitte",
                "snack", "lakritz", "waffel", "nuss-nougat", "nougat", "popcorn", "salzstange")),
    ("drinks", ("wasser", "saft", "cola", "limo", "bier", "wein", "sekt", "schorle", "tee", "kaffee",
                "getränk", "smoothie", "energy", "radler", "espresso", "kakao", "hafermilch", "sojamilch",
                "mandelmilch", "drink", "glühwein", "punsch", "heißer", "heisser")),
    ("pantry", ("passiert", "kokosmilch", "nudel", "spaghetti", "penne", "fusilli", "reis", "mehl", "zucker",
                "salz", "öl", "essig", "senf", "ketchup", "mayo", "soße", "sauce", "konserve", "dose",
                "linsen", "bohnen", "kichererbsen", "haferflocken", "müsli", "cornflakes", "honig",
                "marmelade", "aufstrich", "nutella", "gewürz", "pfeffer", "brühe", "suppe", "tomatenmark",
                "couscous", "bulgur", "mais", "thunfisch", "sardinen", "nüsse", "mandeln", "rosinen",
                "backpulver", "hefe", "pesto", "tofu", "gurken im glas", "oliven", "sauerkraut", "erdnuss",
                "zimt", "kurkuma", "muskat", "vanill", "cranberr", "getrocknet", "datteln", "walnüsse",
                "haselnüsse", "cashew", "pistazie")),
    ("eggs", ("eier",)),
    ("dairy", ("milch", "joghurt", "jogurt", "quark", "käse", "butter", "sahne", "schmand", "frischkäse",
               "mozzarella", "gouda", "parmigiano", "hirtenkäse", "grana padano", "edamer", "emmentaler", "gelderländer", "parmesan", "feta", "skyr",
               "kefir", "margarine", "camembert", "mascarpone", "ricotta", "crème", "creme fraiche", "pudding")),
    ("fish", ("lachs", "fisch", "forelle", "garnele", "muschel", "shrimp", "tintenfisch", "calamar", "hering", "makrele", "scholle", "kabeljau", "seelachs")),
    ("meat", ("schinken", "wurst", "salami", "hack", "hähnchen", "hühner", "pute", "schnitzel", "steak",
              "fleisch", "speck", "bacon", "bratwurst", "leberwurst", "kotelett", "gulasch", "filet",
              "nuggets", "mortadella", "lyoner", "aufschnitt", "rind", "schwein", "geflügel")),
    ("bakery", ("brot", "brötchen", "toast", "kuchen", "croissant", "baguette", "brezel", "semmel", "gebäck",
                "teilchen", "muffin", "torte", "fladen", "wrap", "tortilla", "knäcke", "zwieback")),
    ("fruit", ("banane", "apfel", "äpfel", "birne", "orange", "zitrone", "limette", "traube", "erdbeer",
               "himbeer", "heidelbeer", "kiwi", "mango", "ananas", "melone", "pfirsich", "nektarine",
               "kirsche", "pflaume", "mandarine", "clementine", "avocado", "beeren", "obst", "grapefruit")),
    ("vegetables", ("tomate", "gurke", "paprika", "zwiebel", "knoblauch", "karotte", "möhre", "kartoffel",
                    "salat", "spinat", "brokkoli", "blumenkohl", "zucchini", "aubergine", "pilz", "champignon",
                    "lauch", "porree", "kohl", "kürbis", "radieschen", "sellerie", "gemüse", "rucola",
                    "mais", "erbsen", "fenchel", "ingwer", "petersilie", "basilikum", "schnittlauch",
                    "rote bete", "süßkartoffel", "kohlrabi", "spargel", "romana", "eisberg", "röschen",
                    "romanesco")),
]  # fmt: skip


@dataclass(frozen=True)
class Norm:
    name: str
    category: str | None

    @property
    def is_food(self) -> bool:
        return self.category in FOOD or self.category in DRINKS

    @property
    def is_nonfood(self) -> bool:
        return self.category in NONFOOD


def _fold(s: str) -> str:
    return s.translate(str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"}))


_FOLDED = [(cat, tuple(_fold(w) for w in words)) for cat, words in CATEGORIES]


def categorize(name: str) -> str | None:
    """First category with a keyword in the name; umlauts also match their ae/oe/ue spelling."""
    low = name.casefold() + " "
    low2 = _fold(low)
    for cat, words in _FOLDED:
        if any(w in low2 for w in words):
            return cat
    return None


def normalize(raw: str) -> Norm:
    """'H-Milch 1,5%' -> Norm('Milch', 'dairy'); category None = unclear."""
    text = raw.strip()
    for pat, rep in ABBREV:
        text = re.sub(pat, rep, text, flags=re.IGNORECASE)
    words: list[str] = []
    for tok in re.split(r"[\s.,/]+", text):
        tok = tok.strip("()*-+")
        if not tok or re.search(r"[\d%]", tok) or tok.casefold() in DROP:
            continue
        words.append(tok)
    name = " ".join(w if w.casefold() not in SMALL else w.casefold() for w in words)
    name = " ".join(
        w[:1].upper() + w[1:] if w.islower() and w.casefold() not in SMALL else w for w in name.split()
    )
    # "Bio"-prefixed words glued to the product ("Biovollmilch") lose the prefix
    name = re.sub(r"\b[Bb]io(?=[a-zäöü]{4,})", "", name).strip()
    name = name[:1].upper() + name[1:]
    return Norm(name, categorize(name) or categorize(raw))
