# ruff: noqa: E501
"""The starter exercise library, copied into each instance's workouts.db on first start.

Each entry: (key, English name, German name, kind, aliases). `kind` is ``weight`` (kg × reps), ``bodyweight``
(reps, optional added weight), ``time`` (seconds) or ``distance`` (metres). Aliases are matched after
`norm` (lower case, umlauts folded, no punctuation), so "Bankdrücken", "bankdruecken" and "bank druecken"
all land on bench press."""

from __future__ import annotations

import re
import unicodedata

Entry = tuple[str, str, str, str, tuple[str, ...]]

STARTER: tuple[Entry, ...] = (
    # chest
    ("bench_press", "Bench press", "Bankdrücken", "weight", ("bench", "flat bench", "bankdruecken", "bank")),
    ("incline_bench", "Incline bench press", "Schrägbankdrücken", "weight", ("incline bench", "incline press", "schraegbank", "schrägbank")),
    ("dumbbell_bench", "Dumbbell bench press", "Kurzhantel-Bankdrücken", "weight", ("db bench", "dumbbell press", "kh bankdruecken", "kurzhantel bankdruecken")),
    ("chest_fly", "Chest fly", "Butterfly", "weight", ("fly", "flys", "flies", "pec deck", "fliegende")),
    ("push_up", "Push-up", "Liegestütz", "bodyweight", ("push up", "push ups", "pushups", "pushup", "liegestuetz", "liegestuetze", "liegestütze")),
    ("dips", "Dips", "Dips", "bodyweight", ("dip", "barrenstuetz", "barrenstütz")),
    # back
    ("deadlift", "Deadlift", "Kreuzheben", "weight", ("dl", "deadlifts", "kreuzhebe")),
    ("romanian_deadlift", "Romanian deadlift", "Rumänisches Kreuzheben", "weight", ("rdl", "romanian", "rumaenisches kreuzheben")),
    ("barbell_row", "Barbell row", "Langhantelrudern", "weight", ("row", "rows", "bent over row", "rudern", "vorgebeugtes rudern")),
    ("dumbbell_row", "Dumbbell row", "Kurzhantelrudern", "weight", ("db row", "one arm row", "einarmiges rudern")),
    ("cable_row", "Seated cable row", "Rudern am Kabel", "weight", ("cable row", "seated row", "kabelrudern", "rudermaschine sitzend")),
    ("lat_pulldown", "Lat pulldown", "Latzug", "weight", ("pulldown", "lat pull", "lat pull down", "latziehen")),
    ("pull_up", "Pull-up", "Klimmzug", "bodyweight", ("pull up", "pull ups", "pullups", "pullup", "klimmzuege", "klimmzüge")),
    ("back_extension", "Back extension", "Rückenstrecker", "bodyweight", ("hyperextension", "hyperextensions", "rueckenstrecker")),
    ("face_pull", "Face pull", "Face Pull", "weight", ("face pulls", "facepull")),
    ("shrug", "Shrug", "Shrugs", "weight", ("shrugs", "schulterheben")),
    # legs
    ("squat", "Squat", "Kniebeuge", "weight", ("squats", "back squat", "kniebeugen")),
    ("front_squat", "Front squat", "Frontkniebeuge", "weight", ("front squats", "frontkniebeugen")),
    ("goblet_squat", "Goblet squat", "Goblet Squat", "weight", ("goblet",)),
    ("leg_press", "Leg press", "Beinpresse", "weight", ("legpress",)),
    ("lunge", "Lunges", "Ausfallschritte", "weight", ("lunge", "ausfallschritt")),
    ("bulgarian_split_squat", "Bulgarian split squat", "Bulgarische Kniebeuge", "weight", ("split squat", "bss", "bulgarian")),
    ("leg_extension", "Leg extension", "Beinstrecker", "weight", ("leg extensions",)),
    ("leg_curl", "Leg curl", "Beinbeuger", "weight", ("leg curls", "hamstring curl")),
    ("hip_thrust", "Hip thrust", "Hip Thrust", "weight", ("hip thrusts", "glute bridge", "hueftheben", "hüftheben")),
    ("calf_raise", "Calf raise", "Wadenheben", "weight", ("calf raises", "calves", "waden")),
    ("step_up", "Step-up", "Step-up", "weight", ("step up", "step ups", "aufsteiger")),
    ("adductor", "Hip adduction", "Adduktoren", "weight", ("adduction", "adductors", "adduktorenmaschine")),
    ("abductor", "Hip abduction", "Abduktoren", "weight", ("abduction", "abductors", "abduktorenmaschine")),
    # shoulders
    ("overhead_press", "Overhead press", "Schulterdrücken", "weight", ("ohp", "military press", "shoulder press", "schulterdruecken")),
    ("dumbbell_shoulder_press", "Dumbbell shoulder press", "Kurzhantel-Schulterdrücken", "weight", ("db shoulder press", "kh schulterdruecken")),
    ("lateral_raise", "Lateral raise", "Seitheben", "weight", ("lateral raises", "side raise", "side raises", "seitheben kurzhantel")),
    ("rear_delt_fly", "Rear delt fly", "Reverse Butterfly", "weight", ("reverse fly", "rear delt", "reverse flys")),
    ("arnold_press", "Arnold press", "Arnold Press", "weight", ()),
    # arms
    ("bicep_curl", "Biceps curl", "Bizepscurl", "weight", ("curl", "curls", "bicep curl", "bicep curls", "biceps curls", "bizeps", "bizepscurls")),
    ("hammer_curl", "Hammer curl", "Hammercurl", "weight", ("hammer curls", "hammercurls")),
    ("triceps_pushdown", "Triceps pushdown", "Trizepsdrücken am Kabel", "weight", ("pushdown", "pushdowns", "tricep pushdown", "trizepsdruecken", "trizeps kabel")),
    ("skull_crusher", "Skull crusher", "French Press", "weight", ("skull crushers", "french press", "stirndruecken", "stirndrücken")),
    ("overhead_triceps", "Overhead triceps extension", "Trizeps über Kopf", "weight", ("overhead extension", "trizeps ueber kopf")),
    ("close_grip_bench", "Close-grip bench press", "Enges Bankdrücken", "weight", ("close grip bench", "cgbp", "enges bankdruecken")),
    # core
    ("plank", "Plank", "Unterarmstütz", "time", ("planks", "unterarmstuetz", "planke")),
    ("side_plank", "Side plank", "Seitstütz", "time", ("side planks", "seitstuetz")),
    ("crunch", "Crunch", "Crunch", "bodyweight", ("crunches", "bauchpresse")),
    ("sit_up", "Sit-up", "Sit-up", "bodyweight", ("sit up", "sit ups", "situps", "situp")),
    ("hanging_leg_raise", "Hanging leg raise", "Beinheben hängend", "bodyweight", ("leg raise", "leg raises", "beinheben")),
    ("russian_twist", "Russian twist", "Russian Twist", "bodyweight", ("russian twists",)),
    ("ab_wheel", "Ab wheel rollout", "Bauchroller", "bodyweight", ("ab wheel", "rollout", "rollouts", "ab roller")),
    ("cable_crunch", "Cable crunch", "Kabel-Crunch", "weight", ("cable crunches", "kabelcrunch")),
    # full body / other
    ("kettlebell_swing", "Kettlebell swing", "Kettlebell Swing", "weight", ("kb swing", "swings", "kettlebell swings")),
    ("clean", "Power clean", "Umsetzen", "weight", ("clean", "power cleans", "cleans")),
    ("burpee", "Burpee", "Burpee", "bodyweight", ("burpees",)),
    ("farmers_walk", "Farmer's walk", "Farmer's Walk", "weight", ("farmers walk", "farmer walk", "farmers carry", "bauernlauf")),
    ("box_jump", "Box jump", "Box Jump", "bodyweight", ("box jumps",)),
    ("chin_up", "Chin-up", "Klimmzug Untergriff", "bodyweight", ("chinup", "chinups", "untergriff klimmzug")),
    ("inverted_row", "Inverted row", "Rudern am Körper", "bodyweight", ("australian pull up", "koerperrudern")),
    # cardio
    ("rowing_machine", "Rowing machine", "Rudergerät", "distance", ("rower", "erg", "rudergeraet", "rudermaschine")),
    ("treadmill", "Treadmill", "Laufband", "distance", ("run", "running", "laufen")),
    ("bike", "Exercise bike", "Ergometer", "distance", ("bike", "cycling", "fahrrad", "radfahren", "spinning")),
    ("stairmaster", "Stair climber", "Stepper", "time", ("stairmaster", "stair climber", "treppensteiger")),
    ("elliptical", "Elliptical", "Crosstrainer", "time", ("cross trainer", "crosstrainer")),
    ("jump_rope", "Jump rope", "Seilspringen", "time", ("skipping", "seilspringen", "springseil")),
)  # fmt: skip

KINDS = ("weight", "bodyweight", "time", "distance")
MUSCLES = (
    "chest",
    "back",
    "shoulders",
    "biceps",
    "triceps",
    "legs",
    "glutes",
    "core",
    "full_body",
    "cardio",
    "other",
)
EQUIPMENT = ("barbell", "dumbbell", "machine", "cable", "bodyweight", "band", "kettlebell", "none", "other")
_FOLD = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})


def norm(s: str) -> str:
    """Lower case, umlauts folded to ae/oe/ue, other accents dropped, punctuation and hyphens -> space."""
    s = s.casefold().translate(_FOLD)
    s = "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^a-z0-9 ]+", " ", s).split())


def keys_for(en: str, de: str, aliases: tuple[str, ...] | list[str]) -> set[str]:
    """Every normalized form an exercise answers to (also without spaces: "pull ups" == "pullups")."""
    out: set[str] = set()
    for a in (en, de, *aliases):
        n = norm(a)
        if n:
            out |= {n, n.replace(" ", "")}
    return out


CARDIO_KEYS = frozenset({"rowing_machine", "treadmill", "bike", "stairmaster", "elliptical", "jump_rope"})
INCLINE_KEYS = frozenset({"treadmill", "elliptical"})


def is_cardio(key: str, muscle: str = "") -> bool:
    """Cardio machines: speed, incline and level apply (and a weight never does)."""
    return key in CARDIO_KEYS or muscle == "cardio"


def allows_incline(key: str, muscle: str = "", custom: bool = False) -> bool:
    return key in INCLINE_KEYS or (custom and muscle == "cardio")
