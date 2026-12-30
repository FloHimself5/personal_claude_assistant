#!/usr/bin/env python3
"""Create or refresh the isolated, fictional ``demo`` instance used for README screenshots.

    uv run python scripts/screenshots/seed_demo.py            # root: $JARVIS_DEMO_ROOT or ~/Jarvis-demo

Its own root (never the real ``~/Jarvis``), no share points, no real data: owner "Alex Example", fictional
places and companies. Every run wipes the instance's ``data/`` and reseeds it (paired devices included).
Refuses to run when the demo ``.env`` holds a real-looking token. Run it with the demo server stopped."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path

import yaml

NAME = "demo"
PARTNER = "sam"
"""A second, nearly empty instance beside the demo, so that the admin console has a household to show."""
PORT = int(os.environ.get("JARVIS_DEMO_PORT") or 8799)
OWNER = "Alex Example"
USER_ID = "alex"
PUBLIC_URL = f"http://10.0.2.2:{PORT}"  # the Android emulator's alias for the Mac's localhost
DEFAULT_ROOT = "~/Jarvis-demo"
PLAN_FILE = "plan-usage.json"
SECRET_NAME = re.compile(r"TOKEN|KEY|SECRET|PASS(WORD)?|CREDENTIAL", re.I)
SAFE_VALUE = re.compile(r"^(demo[-_ ].*|demo|<.*>|xxx+|changeme)?$", re.I)


class RefusedError(SystemExit):
    pass


def check_env_file(path: Path) -> None:
    """Refuse (RefusedError) when ``.env`` has a non-empty secret-looking value that is not a demo marker."""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip().strip("'\"")
        if SECRET_NAME.search(key) and not SAFE_VALUE.match(value):
            raise RefusedError(
                f"refusing: {path} has a real-looking value for {key.strip()} (demo .env may only hold "
                "empty or 'demo-...' placeholders). Remove it; the demo needs no secrets."
            )


def check_root(root: Path) -> None:
    """The demo must never be a member of a share point."""
    reg = root / "instances.yaml"
    if not reg.is_file():
        return
    data = yaml.safe_load(reg.read_text(encoding="utf-8")) or {}
    for feature, names in (data.get("shared") or {}).items():
        if NAME in (names or []):
            raise RefusedError(f"refusing: {reg} lists {NAME} in shared.{feature}; remove it first")


def demo_config(home: Path, name: str = NAME, port: int = PORT) -> dict:
    return {
        "channels": {"discord": {"enabled": False, "allowed_users": [], "slash_commands": False}},
        "notify": {"target": "app"},
        "agent": {"workspace": "./workspace", "web": {"enabled": False}},
        "delegation": {"enabled": False},
        "reminders": {"enabled": False},
        "dashboard": {
            "enabled": True,
            "host": "127.0.0.1",
            "port": port,
            "public_url": PUBLIC_URL.replace(str(PORT), str(port)),
            # fictional plan usage, never the real ~/.claude/plan-usage.json
            "plan_usage_file": str(home / "data" / PLAN_FILE),
        },
        "discord_board": {"enabled": False},
        "routines": {"enabled": False},
        "credits": {"enabled": True, "notice": False},
        "calendar": {"enabled": False},
        "health": {"enabled": False},
        "context": {"enabled": False},
        "doctor": {"enabled": False},
        "media": {"enabled": False},
        "tts": {"enabled": False},
        "mail_listener": {"enabled": False},
        "debugger": {"enabled": False},
        "warnings": {"enabled": False},
        "transit": {"enabled": False},
        "driving": {"enabled": False},
        "commute": {"enabled": False},
        "location": {"enabled": False},
        "parking": {"enabled": False},
        "connectivity": {"enabled": False},
        "messages": {"enabled": False},
        "app": {"enabled": True, "user_id": USER_ID, "session": "separate"},
        "smarthome": {"enabled": True, "hue": {"host": "127.0.0.1", "credentials": "hue/credentials.json"}},
        "kitchen": {"enabled": True, "open_food_facts": False},
        "mealplan": {"enabled": True},
        "expenses": {"enabled": True, "monthly_report": False},
        "contracts": {"enabled": True, "hour": 23},
        "workouts": {"enabled": True, "rest_seconds": 90},
        "plugs": {
            "enabled": True,
            "readings_interval_seconds": 0,
            # never contacted: demo_server.py answers for them
            "devices": [
                {"name": "Washing machine", "host": "washer.invalid", "critical": True},
                {"name": "Desk", "host": "desk.invalid"},
                {"name": "Coffee machine", "host": "coffee.invalid"},
                {"name": "Reading lamp", "host": "lamp.invalid", "light": True},
            ],
        },
        "claude_login": {"enabled": False},
        "backup": {"enabled": False},
        "security": {"enabled": False},
        "interests": {"enabled": False},
        "learning": {"enabled": True, "language": "fr", "quiz_per_day": 0, "train_offer": False},
        "checkups": {"enabled": False},
        "instance": {"name": name, "color": "#3f8cff" if name == NAME else "#e0709c"},
    }


def ensure_instance(root: Path, name: str = NAME, port: int = PORT, person: str = OWNER.split()[0]) -> Path:
    from personal_claude_assistant.instances import cli
    from personal_claude_assistant.instances.home import instance_dir

    home = instance_dir(name, root)
    if not home.exists():
        rc = cli.main(["--root", str(root), "new", name, "--port", str(port), "--no-service"])
        if rc:
            raise SystemExit(f"jarvis-instances new failed ({rc})")
    reg = root / "instances.yaml"
    data = yaml.safe_load(reg.read_text(encoding="utf-8"))
    data["admin"] = NAME  # the partner's role is "user"
    for entry in data["instances"]:
        if entry["name"] == name:
            entry["person"] = person  # the app greets "Alex", not "Demo"
    reg.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return home


def write_files(home: Path, port: int = PORT) -> None:
    assert home.name in (NAME, PARTNER) and home.parent.name == "instances", home
    (home / "config.yaml").write_text(
        "# Generated by scripts/screenshots/seed_demo.py; fictional demo data only.\n"
        + yaml.safe_dump(demo_config(home, home.name, port), sort_keys=False),
        encoding="utf-8",
    )
    (home / ".env").write_text(
        "# demo instance: no secrets\nDISCORD_TOKEN=\nANTHROPIC_API_KEY=\n", encoding="utf-8"
    )
    os.chmod(home / ".env", 0o600)
    for sub in ("data", "workspace"):
        shutil.rmtree(home / sub, ignore_errors=True)
    (home / "data" / "hue").mkdir(parents=True)
    (home / "workspace").mkdir()
    (home / "workspace" / "SOUL.md").write_text(
        "You are Jarvis, Alex Example's assistant (demo).\n", encoding="utf-8"
    )
    (home / "data" / "hue" / "credentials.json").write_text(
        json.dumps({"username": "demo-user", "clientkey": "demo-key"}), encoding="utf-8"
    )


# ---- seeding ---------------------------------------------------------------------------------------


def today_at(h: int, m: int = 0, days: int = 0) -> datetime:
    d = date.today() + timedelta(days=days)
    return datetime.combine(d, time(h, m)).astimezone()


def seed_chat(data: Path) -> None:
    from personal_claude_assistant.channels.app_ch import card_json
    from personal_claude_assistant.channels.app_log import AppLog
    from personal_claude_assistant.core.interfaces import Card, CardStat
    from personal_claude_assistant.delegation.report import Report, needs_rows, report_card

    clock = [0.0]
    log = AppLog(data / "app.db", clock=lambda: clock[0])

    def add(role: str, hm: tuple[int, int], text: str, card: Card | None = None, **body) -> None:
        clock[0] = today_at(*hm).timestamp()
        b = {"card": card_json(card), "actions": [], "actions_open": False, "files": [], "reply_to": None}
        log.add_message(USER_ID, role, text, {**b, **body})

    add("user", (7, 42), "Good morning, what's on today?")
    add(
        "assistant",
        (7, 42),
        "Morning, Alex. Today: design sync at 10:30 in Studio Larkspur, lunch with Sam at 13:00 and "
        "the dentist at 15:30. Leave by 10:08 for the first one; the T2 is running 3 min late.",
    )
    from personal_claude_assistant.demo import route_card

    add("assistant", (7, 43), "🚗 Home → Studio Larkspur: 24 min (+3 min traffic)", route_card())
    add("user", (8, 5), "Add oat milk and coffee beans to the shopping list")
    add("assistant", (8, 5), "Added oat milk and coffee beans. 6 items are open now; Sam added the lemons.")
    trip = Report(
        status="partial",
        headline="Port Alder trip: 3 options ready",
        counts={"options": "3", "flights": "12", "hotels": "8"},
        actions=["Compared flights and hotels for 3 nights in May", "Shortlisted 3 options under 600 EUR"],
        needs_user=["Which weekend works: May 8-11 or May 15-18?"],
        structured=True,
    )
    add(
        "assistant",
        (8, 31),
        "Trip research finished.",
        report_card(
            "🧳 Trip research · 4 min",
            trip,
            rows=needs_rows(trip),
            stats=[CardStat("options", "3"), CardStat("flights", "12"), CardStat("hotels", "8")],
            body="I found three good options. The cheapest is a direct flight on a Friday evening with a "
            "small hotel near the old town; the other two trade price for a longer stay.",
        ),
        importance="job",
    )
    review = Report(
        status="done",
        headline="Weekly review: 14 tasks closed",
        counts={"closed": "14", "open": "6", "overdue": "1"},
        actions=["Closed 14 tasks", "Moved 2 tasks to next week"],
        structured=True,
    )
    add(
        "assistant",
        (9, 2),
        "Weekly review finished.",
        report_card(
            "📅 Weekly review · 2 min",
            review,
            stats=[CardStat("closed", "14"), CardStat("open", "6"), CardStat("overdue", "1")],
            body="A calm week: 14 tasks done, 6 still open. One is overdue: watering the plants.",
        ),
        importance="job",
    )
    add("user", (9, 38), "Dim the living room lights")
    add("assistant", (9, 38), "Done. The living room is on the Relax scene at 40%.")
    log.close()


def seed_jobs_todos(data: Path) -> None:
    from personal_claude_assistant.delegation.report import Report
    from personal_claude_assistant.delegation.store import JobStore
    from personal_claude_assistant.todos.store import TodoStore

    db = data / "state.db"
    todos = TodoStore(db)
    d = date.today()
    todos.add("Water the plants", "short", (d - timedelta(days=1)).isoformat())
    todos.add("Book train tickets", "short", d.isoformat())
    todos.add("Pick up the parcel", "short", f"{d.isoformat()} 17:30")
    todos.add("Send invoice to Fernway Books", "short", (d + timedelta(days=1)).isoformat())
    todos.add("Renew library card", "long")
    todos.add("Plan the garden bed layout", "long")
    todos.close()

    jobs = JobStore(db)
    rep = Report(
        status="partial",
        headline="Port Alder trip: 3 options ready",
        actions=["Compared flights and hotels"],
        needs_user=["Which weekend works: May 8-11 or May 15-18?"],
        structured=True,
    )
    for agent, task, report in (
        ("trip_research", "Research a 3-night Port Alder trip in May", rep),
        ("weekly_review", "Weekly review of tasks and calendar", None),
    ):
        j = jobs.create(agent, task, "app", USER_ID)
        jobs.update(
            j.id,
            status="done",
            summary=report.headline if report else "Weekly review: 14 tasks closed",
            report_json=report.to_json() if report else None,
        )
        at = today_at(8, 31) if report else today_at(9, 2)  # finished this morning (fixed time)
        jobs._db.execute(
            "UPDATE jobs SET created_at=?, updated_at=? WHERE id=?", (at.isoformat(),) * 2 + (j.id,)
        )
        jobs._db.commit()
    # one job that needs the user, one still running
    extra = (
        ("trip_research", "Compare Port Alder hotels near the old town", "waiting", None, (9, 20)),
        ("inbox_triage", "Sort this week's newsletters into folders", "running", None, (9, 35)),
        (
            "weekly_review",
            "Prepare the Friday planning notes",
            "done",
            "Planning notes ready: 5 priorities",
            (9, 10),
        ),
    )
    for agent, task, status, summary, hm in extra:
        j = jobs.create(agent, task, "app", USER_ID)
        jobs.update(j.id, status=status, summary=summary, turns=6 if status != "done" else 9)
        at = today_at(*hm)
        jobs._db.execute(
            "UPDATE jobs SET created_at=?, updated_at=? WHERE id=?", (at.isoformat(),) * 2 + (j.id,)
        )
        jobs._db.commit()


def seed_plan_usage(data: Path) -> None:
    """Fictional Claude plan usage for the dashboard card (the demo config points at this file)."""
    now = datetime.now().astimezone()

    def soon(**kw: int) -> int:
        return int((now + timedelta(**kw)).timestamp())

    (data / PLAN_FILE).write_text(
        json.dumps(
            {
                "updated_at": int(now.timestamp()),
                "five_hour": {
                    "used_percentage": 27,
                    "resets_at": int((now + timedelta(hours=3)).timestamp()),
                },
                "seven_day": {"used_percentage": 41, "resets_at": int((now + timedelta(days=3)).timestamp())},
            }
        ),
        encoding="utf-8",
    )


def seed_usage(data: Path) -> None:
    """Two weeks of invented token use and a credit balance, so the dashboard has something to show."""
    from personal_claude_assistant.usage.credits import CreditStore
    from personal_claude_assistant.usage.events import UsageStore

    usage = UsageStore(data / "state.db")
    now = datetime.now().astimezone()
    for back in range(14):
        for turn in range(3 + (back * 5) % 4):
            tokens = {
                "input_tokens": 900 + 60 * turn,
                "output_tokens": 420,
                "cache_read_input_tokens": 21_000,
            }
            agent = ("trip_research", "inbox_triage", None)[turn % 3]
            usage.record(
                "agent" if agent else "chat", f"demo-{back}-{turn}", "claude-sonnet-5-6", tokens,
                0.03 + 0.01 * turn, agent=agent, ts=now - timedelta(days=back, minutes=7 * turn),
            )  # fmt: skip
    credits = CreditStore(data / "state.db")
    credits.set_rate(date.today().isoformat(), "EUR", 0.92)
    credits.add_calibration(18.4, "demo", ts=(now - timedelta(days=2)).timestamp())


def seed_kitchen(data: Path) -> None:
    from personal_claude_assistant.kitchen.store import KitchenStore

    s = KitchenStore(data / "kitchen.db", instance=NAME)
    other = KitchenStore(data / "kitchen.db", instance="sam")
    d = date.today()

    def bb(days: int) -> str:
        return (d + timedelta(days=days)).isoformat()

    for name, qty, unit, loc, days in (
        ("Spaghetti", 500, "g", "pantry", 300),
        ("Canned tomatoes", 3, "pcs", "pantry", 400),
        ("Chickpeas", 2, "pcs", "pantry", 365),
        ("Basmati rice", 1000, "g", "pantry", 500),
        ("Eggs", 6, "pcs", "fridge", 9),
        ("Greek yogurt", 500, "g", "fridge", 2),
        ("Parmesan", 150, "g", "fridge", 30),
        ("Spinach", 200, "g", "fridge", 3),
    ):
        s.stock_add(name, qty, unit, loc, bb(days))
    for name, qty, unit in (
        ("Oat milk", 2, "l"),
        ("Coffee beans", 500, "g"),
        ("Bananas", 6, "pcs"),
        ("Olive oil", 1, "l"),
        ("Cherry tomatoes", 400, "g"),
    ):
        s.shopping_add(name, qty, unit)
    other.shopping_add("Lemons", 4, "pcs")
    s.recipe_add(
        "Lemon Garlic Spaghetti",
        [
            {"name": "Spaghetti", "qty": 200, "unit": "g"},
            {"name": "Lemons", "qty": 1, "unit": "pcs"},
            {"name": "Parmesan", "qty": 40, "unit": "g"},
            {"name": "Olive oil", "qty": 3, "unit": "ml"},
        ],
        ["Boil the pasta.", "Toss with lemon zest, oil and parmesan."],
        servings=2,
        time_min=20,
        tags=["quick", "vegetarian"],
    )
    s.recipe_add(
        "Chickpea Spinach Curry",
        [
            {"name": "Chickpeas", "qty": 1, "unit": "pcs"},
            {"name": "Spinach", "qty": 150, "unit": "g"},
            {"name": "Canned tomatoes", "qty": 1, "unit": "pcs"},
            {"name": "Basmati rice", "qty": 150, "unit": "g"},
        ],
        ["Simmer chickpeas and tomatoes with spices.", "Stir in spinach; serve over rice."],
        servings=2,
        time_min=30,
        tags=["vegan"],
    )
    for title, minutes, tags, names, steps in RECIPES:
        items = [{"name": n, "qty": q, "unit": u} for n, q, u in names]
        s.recipe_add(title, items, steps, servings=2, time_min=minutes, tags=tags)
    other.close()
    s.close()


RECIPES = (
    (
        "Shakshuka",
        25,
        ["vegetarian", "one pan"],
        (("Eggs", 4, "pcs"), ("Canned tomatoes", 1, "pcs"), ("Onions", 1, "pcs"), ("Bell peppers", 1, "pcs")),
        [
            "Soften onion and pepper.",
            "Add the tomatoes, simmer.",
            "Crack in the eggs and cover for 6 minutes.",
        ],
    ),
    (
        "Tomato Risotto",
        35,
        ["vegetarian"],
        (("Risotto rice", 180, "g"), ("Cherry tomatoes", 250, "g"), ("Parmesan", 50, "g")),
        ["Toast the rice.", "Add stock little by little.", "Fold in tomatoes and parmesan."],
    ),
    (
        "Salmon with Lemon Potatoes",
        40,
        ["oven"],
        (("Salmon fillet", 300, "g"), ("Potatoes", 500, "g"), ("Lemons", 1, "pcs")),
        ["Roast the potatoes for 25 minutes.", "Add the salmon for the last 12 minutes."],
    ),
    (
        "Vegetable Fried Rice",
        20,
        ["quick"],
        (("Basmati rice", 200, "g"), ("Eggs", 2, "pcs"), ("Carrots", 2, "pcs"), ("Soy sauce", 30, "ml")),
        ["Fry the vegetables.", "Add rice and soy sauce.", "Stir in the eggs."],
    ),
    (
        "Yogurt Pancakes",
        15,
        ["breakfast"],
        (("Greek yogurt", 200, "g"), ("Eggs", 2, "pcs"), ("Flour", 150, "g")),
        ["Whisk everything.", "Fry small pancakes over medium heat."],
    ),
)


def seed_meal_plan(data: Path) -> None:
    """This week's dinners, already accepted."""
    from personal_claude_assistant.kitchen.store import KitchenStore
    from personal_claude_assistant.mealplan.planner import Day
    from personal_claude_assistant.mealplan.store import MealPlanStore, Plan

    kitchen = KitchenStore(data / "kitchen.db", instance=NAME)
    ids = {r.title: r.id for r in kitchen.recipes()}
    kitchen.close()
    first = date.today() - timedelta(days=date.today().weekday())
    evenings = (
        "Vegetable Fried Rice",
        "Chickpea Spinach Curry",
        "Shakshuka",
        "Lemon Garlic Spaghetti",
        None,
        "Salmon with Lemon Potatoes",
        "Tomato Risotto",
    )
    days = []
    for i, title in enumerate(evenings):
        iso = (first + timedelta(days=i)).isoformat()
        cook = "admin" if i % 2 == 0 else "partner"
        days.append(
            Day(iso, recipe_id=ids[title], cook=cook) if title else Day(iso, kind="out", reasons=["Choir"])
        )
    store = MealPlanStore(data / "mealplan.db")
    store.save(Plan(first.isoformat(), status="accepted", days=days, posted=True))
    store.close()


def seed_workouts(data: Path) -> None:
    """Eight weeks of push / pull / legs with slowly rising weights, and the three saved plans."""
    from personal_claude_assistant.workouts.service import SetIn, WorkoutService
    from personal_claude_assistant.workouts.store import WorkoutStore

    clock = [datetime.now()]
    svc = WorkoutService(WorkoutStore(data / "workouts.db"), clock=lambda: clock[0])
    plans = {
        "Push": (("Bench press", 55, 8), ("Overhead press", 32.5, 8), ("Triceps pushdown", 25, 12)),
        "Pull": (("Lat pulldown", 50, 10), ("Barbell row", 45, 8), ("Biceps curl", 12, 12)),
        "Legs": (("Squat", 70, 6), ("Romanian deadlift", 60, 8), ("Calf raise", 60, 15)),
    }
    templates = {}
    for name, rows in plans.items():
        items = [
            {
                "exercise_id": svc.exercise_or_error(ex).id,
                "sets": [{"type": "working", "weight_kg": kg + 5, "reps": reps}] * 3,
                "rest_s": 90,
            }
            for ex, kg, reps in rows
        ]
        templates[name] = svc.create_template(name, items)[0]
    names = list(plans)
    today = date.today()
    sessions = [d for d in range(56, 0, -1) if (today - timedelta(days=d)).weekday() in (0, 2, 4)]
    for n, back in enumerate(sessions):
        name = names[n % 3]
        clock[0] = datetime.combine(today - timedelta(days=back), time(18, 10))
        workout, _ = svc.start(name, templates[name].id)
        for ex, kg, reps in plans[name]:
            for i in range(3):
                clock[0] += timedelta(minutes=4)
                weight = kg + 2.5 * (n // 9)
                svc.log_sets(
                    svc.exercise_or_error(ex),
                    [SetIn(weight_kg=weight, reps=reps - (1 if i == 2 and n % 4 == 0 else 0))],
                    workout_id=workout.id,
                )
        svc.finish(workout.id)
    svc.store.close()


def seed_money(data: Path) -> None:
    """Two months of invented household expenses shared by Alex and Sam, and three contracts."""
    from personal_claude_assistant.contracts.store import Contract, ContractStore
    from personal_claude_assistant.expenses.service import ExpenseService
    from personal_claude_assistant.expenses.store import ExpenseStore

    svc = ExpenseService(ExpenseStore(data / "expenses.db"), NAME, {NAME: "Alex", "sam": "Sam"})
    today = date.today()
    rows = (
        (0, "Bakery", 860, "Alex", "groceries"),
        (1, "Groceries", 5432, "Sam", "groceries"),
        (2, "Cinema tickets", 2600, "Alex", "fun"),
        (4, "Groceries", 3875, "Alex", "groceries"),
        (6, "Train tickets", 4980, "Sam", "transport"),
        (8, "Dinner at Cafe Saffron", 4650, "Alex", "restaurant"),
        (11, "Electricity", 7400, "Alex", "home"),
        (13, "Groceries", 6120, "Sam", "groceries"),
        (17, "Pharmacy", 1890, "Sam", "health"),
        (20, "Plant pots", 2350, "Alex", "home"),
    )
    for month in range(2):  # three months would look like subscriptions and fill the inbox
        for back, what, cents, payer, category in rows:
            day = today - timedelta(days=back + 30 * month)
            svc.add(
                what, cents + 137 * month, day=day, payer=payer, category=category, source="import",
                notify=False,
            )  # fmt: skip
    svc.store.close()

    store = ContractStore(data / "contracts.db")
    now = datetime.now().astimezone()
    start = (today - timedelta(days=300)).isoformat()
    for name, provider, category, cents, notice in (
        ("Internet", "Fernlink", "internet", 3499, "1 month"),
        ("Gym", "Ironleaf", "gym", 2990, "3 months"),
        ("Music streaming", "Humdrum", "music", 1099, "1 month"),
    ):
        store.insert(
            Contract(
                0, name, provider, category, cents, start=start, min_term="12 months", notice=notice,
                renewal="yearly",
            ),
            now,
        )  # fmt: skip
    store.close()


def seed_lists(data: Path) -> None:
    from personal_claude_assistant.lists.store import ListStore

    store = ListStore(data / "lists.db", me=NAME)
    for name, emoji, done, items in (
        ("Packing", "🧳", 2, ("Passport", "Charger", "Rain jacket", "Camera", "Book for the train")),
        ("Films to watch", "🎬", 1, ("The Paper Lighthouse", "Seven Quiet Winters", "A Map of Tuesday")),
    ):
        row = store.create(name, emoji)
        for i, text in enumerate(items):
            item = store.add(row.id, text)
            if i < done:
                store.set_done(row.id, item.id, True)
    store.close()


def seed_room(data: Path) -> None:
    """The living room for the kiosk's lights panel and the app's Home section (render_room.py)."""
    shutil.copytree(
        Path(__file__).resolve().parent / "demo_room",
        data / "kiosk_rooms" / "living-room",
        ignore=shutil.ignore_patterns("*.html"),
    )


def seed_learning(data: Path) -> None:
    from personal_claude_assistant.learning import fsrs
    from personal_claude_assistant.learning.store import LearningStore
    from personal_claude_assistant.learning.streak import StreakState

    store = LearningStore(data / "learning.db")
    now = datetime.now().astimezone()
    words = [("la boulangerie", "the bakery"), ("le marché", "the market"), ("se promener", "to go for a walk"),  # noqa: E501
             ("la fenêtre", "the window"), ("l'ordinateur", "the computer"), ("la rue", "the street"),
             ("un billet", "a ticket"), ("le quartier", "the neighbourhood"), ("fatigué", "tired"),
             ("la gare", "the station"), ("rentrer", "to go back home"), ("le rendez-vous", "the appointment"),  # noqa: E501
             ("tôt", "early"), ("la cuisine", "the kitchen"), ("la clé", "the key"),
             ("bientôt", "soon"), ("la valise", "the suitcase"), ("réserver", "to book"),
             ("le voyage", "the trip"), ("demain", "tomorrow")]  # fmt: skip
    for i, (fr, en) in enumerate(words):
        cid = store.add_card(fr, en, example=f"Exemple: {fr}.", now=now - timedelta(days=30))
        if cid is None or i >= 14:  # the last 6 stay new
            continue
        when = now - timedelta(days=1 if i % 3 == 0 else 9 - i % 6)  # a few are not due yet
        mem = fsrs.review(fsrs.MemState(), fsrs.GOOD, when)
        if i % 2:
            mem = fsrs.review(mem, fsrs.GOOD, when + timedelta(days=int(mem.stability)))
        store.save_review(cid, mem, fsrs.GOOD, when.date(), when)
    for skill, level in (("read", "B1"), ("listen", "A2"), ("speak", "A2"), ("write", "A2")):
        store.set_level(skill, level)
    store.update_settings(daily_goal_min=10, enabled_on=(date.today() - timedelta(days=30)).isoformat())
    store.save_streak(StreakState(current=12, best=21, freezes=1, last_day=date.today() - timedelta(days=1)))
    for back in [*range(1, 13), *(d for d in range(14, 80) if d % 7 not in (3, 5) and d % 11 != 0)]:
        mins, xp = 6 + (back * 7) % 8, 30 + (back * 13) % 50
        store.add_session(date.today() - timedelta(days=back), mins, xp, "read", reviews=14, correct=11)
    store.close()


def refuse_if_running(port: int = PORT) -> None:
    import urllib.request

    try:
        urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=1)
    except OSError:
        return
    raise RefusedError(f"refusing: something already answers on port {port}; stop the demo first")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", type=Path, default=Path(os.environ.get("JARVIS_DEMO_ROOT") or DEFAULT_ROOT))
    args = ap.parse_args(argv)
    root = args.root.expanduser().resolve()
    check_root(root)
    home = ensure_instance(root)
    check_env_file(home / ".env")
    refuse_if_running()
    check_root(root)
    write_files(home)
    write_files(ensure_instance(root, PARTNER, PORT + 1, "Sam"), PORT + 1)
    data = home / "data"
    seed_chat(data)
    seed_jobs_todos(data)
    seed_plan_usage(data)
    seed_usage(data)
    seed_kitchen(data)
    seed_meal_plan(data)
    seed_workouts(data)
    seed_money(data)
    seed_learning(data)
    seed_lists(data)
    seed_room(data)
    print(f"demo instance seeded: {home} (owner {OWNER}, port {PORT}, root {root})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
