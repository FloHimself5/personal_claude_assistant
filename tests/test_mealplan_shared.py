"""One meal plan for two instances (`mealplan` share point): both write, cooks from each side,
private reasons, merging two existing plans without losing a dinner (dry run, backup, choose), the CLI."""

import json
import sqlite3
import subprocess
import sys
import tarfile
import textwrap
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from personal_claude_assistant.config import MealPlanConfig
from personal_claude_assistant.core.feature import FeatureContext
from personal_claude_assistant.instances import registry, share
from personal_claude_assistant.instances.registry import Instance
from personal_claude_assistant.kitchen.service import KitchenService
from personal_claude_assistant.kitchen.store import KitchenStore
from personal_claude_assistant.mealplan.feature import MealPlanFeature
from personal_claude_assistant.mealplan.merge import Source, merge
from personal_claude_assistant.mealplan.planner import Day
from personal_claude_assistant.mealplan.service import MealPlanService
from personal_claude_assistant.mealplan.store import MealPlanStore, Plan

WEEK = "2026-12-14"
DATES = [f"2026-12-{d}" for d in range(14, 21)]
NAMES = {"alex": "Alex", "sam": "Sam"}


def week(*meals: Any, status: str = "proposed", **kw: Any) -> Plan:
    """Recipe ids, kinds or None per day from Monday."""
    days = []
    for iso, m in zip(DATES, [*meals, *[None] * (7 - len(meals))], strict=True):
        if isinstance(m, int):
            days.append(Day(iso, "recipe", m))
        else:
            days.append(Day(iso, m or "free", cook="out" if m == "out" else "admin"))
    return Plan(WEEK, status, days, **kw)


class Pair:
    def __init__(self, tmp: Path) -> None:
        self.posts: dict[str, list[str]] = {n: [] for n in NAMES}
        self.now = datetime(2026, 12, 14, 16, 30)
        self.svc: dict[str, MealPlanService] = {}
        for me in NAMES:
            st = KitchenStore(tmp / "shared" / "kitchen.db", today=lambda: self.now.date(), instance=me)
            if me == "alex":
                for i in range(1, 9):
                    st.recipe_add(f"Dish {i}", [{"name": f"Thing {i}", "qty": 100, "unit": "g"}])
            other = next(n for n in NAMES if n != me)

            async def post(text, actions=None, me=me, **kw):
                self.posts[me].append(text)
                return ["1"]

            self.svc[me] = MealPlanService(
                MealPlanConfig(enabled=True), KitchenService(st),
                MealPlanStore(tmp / "shared" / "mealplan.db", me, other),
                post=post, clock=lambda: self.now, names={"admin": NAMES[me]}, members=NAMES,
            )  # fmt: skip
        self.alex, self.sam = self.svc["alex"], self.svc["sam"]


@pytest.fixture
def pair(tmp_path):
    p = Pair(tmp_path)
    yield p
    for s in p.svc.values():
        s.store.close()
        s.kstore.close()


def day(svc: MealPlanService, iso: str) -> dict[str, Any]:
    return next(d for d in svc.view(svc.plan_for(iso))["days"] if d["date"] == iso)


async def test_both_see_and_edit_the_same_week(pair):
    await pair.alex.propose(date(2026, 12, 14))
    assert pair.sam.current().week == WEEK
    pair.alex.set_recipe(DATES[1], 3)
    pair.sam.set_recipe(DATES[2], 4)
    assert (day(pair.alex, DATES[2])["recipe"]["id"], day(pair.sam, DATES[1])["recipe"]["id"]) == (4, 3)
    # "me" is always the reader: Alex cooks Tuesday, Sam cooks Wednesday
    assert (day(pair.alex, DATES[1])["cook"], day(pair.alex, DATES[1])["cook_name"]) == ("admin", "Alex")
    assert (day(pair.sam, DATES[1])["cook"], day(pair.sam, DATES[1])["cook_name"]) == ("partner", "Alex")
    pair.sam.set_cook(DATES[1], "admin")
    assert day(pair.alex, DATES[1])["cook_name"] == "Sam"
    pair.sam.accept(pair.sam.current())
    assert pair.alex.tonight(date(2026, 12, 15))["cook"] == "partner"


async def test_a_second_plan_never_replaces_the_partners_unasked(pair):
    first = await pair.alex.propose(date(2026, 12, 14))
    pair.alex.set_recipe(DATES[3], 7)
    again = await pair.sam.propose(date(2026, 12, 14))
    assert again.day(DATES[3]).recipe_id == 7 and first.week == again.week
    pair.alex.mark_cooked(DATES[0])
    cooked = pair.alex.plan_for(DATES[0]).day(DATES[0]).recipe_id
    await pair.sam.propose(date(2026, 12, 14), regenerate=True)  # asked for: but what was cooked stays
    assert pair.alex.plan_for(DATES[0]).day(DATES[0]).recipe_id == cooked


def test_two_processes_write_different_days_at_once(tmp_path):
    """Read-change-write of the whole week from two processes: no change to another day gets lost."""
    db = tmp_path / "mealplan.db"
    st = MealPlanStore(db, "alex", "sam")
    st.save(week())
    code = textwrap.dedent("""
        import sys
        from pathlib import Path
        from personal_claude_assistant.mealplan.store import MealPlanStore
        db, me, other, isos = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4].split(",")
        st = MealPlanStore(Path(db), me, other)
        for n in range(40):
            for iso in isos:
                with st.transaction():
                    p = st.get("2026-12-14")
                    d = p.day(iso)
                    d.kind, d.recipe_id = "recipe", (d.recipe_id or 0) + 1
                    st.save(p)
    """)
    procs = [
        subprocess.Popen([sys.executable, "-c", code, str(db), me, other, ",".join(isos)])
        for me, other, isos in (("alex", "sam", DATES[:4]), ("sam", "alex", DATES[3:]))
    ]
    assert [p.wait(60) for p in procs] == [0, 0]
    got = [d.recipe_id for d in st.get(WEEK).days]
    assert got == [40, 40, 40, 80, 40, 40, 40]  # Thursday was counted up by both
    st.close()


def test_calendar_titles_of_the_planner_are_not_stored(pair, tmp_path):
    p = week(1, 2, "out")
    p.days[0].quick, p.days[0].reasons = True, ["quick: Secret meeting until 19:30", "uses up Milk"]
    p.days[2].reasons = ["Calendar: Secret dinner"]
    p.days[3].reasons = ["Secret class", "not enough recipes"]
    pair.alex.store.save(p)
    assert day(pair.sam, DATES[0])["reasons"] == ["quick: busy evening", "uses up Milk"]
    assert day(pair.sam, DATES[2])["reasons"] == ["eating out"]
    raw = sqlite3.connect(tmp_path / "shared" / "mealplan.db").execute("SELECT days FROM plans").fetchone()[0]
    assert "Secret" not in raw


async def test_each_jarvis_nudges_and_posts_only_for_its_own_person(pair):
    p = week(1, status="accepted")
    p.days[0].cook = "partner"
    pair.alex.store.save(p)
    assert not await pair.alex.nudge() and await pair.sam.nudge() and not await pair.sam.nudge()
    assert not pair.posts["alex"] and len(pair.posts["sam"]) == 1
    await pair.alex.post_plan(pair.alex.current())
    assert pair.alex.current().posted and not pair.sam.current().posted


async def test_only_one_instance_proposes_the_week(pair):
    pair.now = datetime(2026, 12, 13, 18, 5)
    for s in (pair.alex, pair.sam):
        await s.tick(pair.now)
    assert pair.alex.store.weeks() == [WEEK]
    assert len(pair.posts["alex"]) == 1 == len(pair.posts["sam"])  # both get the card of the one plan


def test_both_accept_and_the_list_has_each_item_once(pair):
    pair.alex.store.save(week(1, 2))
    a, b = pair.alex.current(), pair.sam.current()
    pair.alex.accept(a, add_missing=True)
    pair.sam.accept(b, add_missing=True)
    assert sorted(i.text for i in pair.sam.kstore.shopping()) == ["Thing 1", "Thing 2"]


# ---- merging two existing plans --------------------------------------------------------------------


def _own(db: Path, plan: Plan) -> Path:
    st = MealPlanStore(db)
    st.save(plan)
    st.close()
    return db


def _sources(tmp_path: Path, a: Plan, b: Plan) -> list[Source]:
    return [
        Source("alex", _own(tmp_path / "a.db", a), "sam"),
        Source("sam", _own(tmp_path / "b.db", b), "alex"),
    ]


def test_merge_keeps_both_dinners_until_one_is_chosen(pair, tmp_path):
    pair.alex.store.close(), pair.sam.store.close()
    target = tmp_path / "shared" / "mealplan.db"
    target.unlink()
    a = week(1, 2, None, 4, "out", status="accepted")
    b = week(1, 5, 6, "leftovers")
    srcs = _sources(tmp_path, a, b)
    dry = merge(srcs, target, dry_run=True)
    assert not target.exists() and dry.both == [DATES[1], DATES[3]] and dry.dinners == 8
    assert "Dish" not in " ".join(dry.lines())
    assert merge(srcs, target, dry_run=False).both == dry.both

    pair.alex.store = MealPlanStore(target, "alex", "sam")
    pair.sam.store = MealPlanStore(target, "sam", "alex")
    assert pair.sam.current().status == "accepted"
    tue = day(pair.sam, DATES[1])
    assert tue["recipe"]["id"] == 2 and tue["cook_name"] == "Alex"
    assert tue["options"] == [{"id": "recipe-5", "kind": "recipe", "title": "Dish 5", "by": "Sam"}]
    assert day(pair.alex, DATES[0])["options"] == [] and day(pair.alex, DATES[2])["cook_name"] == "Sam"
    # a rerun adds nothing
    assert merge(srcs, target, dry_run=False).both == dry.both
    assert len(day(pair.alex, DATES[1])["options"]) == 1

    pair.alex.choose(DATES[1], "recipe-5")
    got = day(pair.sam, DATES[1])
    assert (got["recipe"]["id"], got["cook"], got["options"]) == (5, "admin", [])
    with pytest.raises(LookupError):
        pair.sam.choose(DATES[1], "recipe-5")  # already decided by the other one
    pair.sam.choose(DATES[3], "")
    assert day(pair.alex, DATES[3])["recipe"]["id"] == 4 and not day(pair.alex, DATES[3])["options"]
    # what was decided stays decided after another run; a dinner planned since then in an own plan is added
    merge(srcs, target, dry_run=False)
    assert day(pair.alex, DATES[1])["options"] == [] == day(pair.alex, DATES[3])["options"]
    _own(srcs[1].db, week(1, 5, 6, "leftovers", None, 8))
    merge(srcs, target, dry_run=False)
    assert day(pair.alex, DATES[5])["recipe"]["id"] == 8


async def test_regenerating_keeps_open_choices(pair, tmp_path):
    p = week(None, 2)
    p.days[1].options = [{"id": "recipe-5", "by": "sam", "day": Day(DATES[1], "recipe", 5).json()}]
    pair.alex.store.save(p)
    await pair.alex.propose(date(2026, 12, 14), regenerate=True)
    assert [o["title"] for o in day(pair.sam, DATES[1])["options"]] == ["Dish 5"]


def test_merge_that_would_lose_a_dinner_writes_nothing(tmp_path, monkeypatch):
    from personal_claude_assistant.mealplan import merge as m

    srcs = _sources(tmp_path, week(1), week(2))
    monkeypatch.setattr(m, "_merge_day", lambda iso, entries: {**entries[0].day, "options": []})
    with pytest.raises(RuntimeError):
        merge(srcs, tmp_path / "t.db", dry_run=False)
    st = MealPlanStore(tmp_path / "t.db", "alex", "sam")
    assert st.weeks() == []
    st.close()


class FakeService:
    def __init__(self, log: list[str], name: str) -> None:
        self.log, self.name = log, name

    def loaded(self) -> bool:
        return True

    def stop(self) -> None:
        self.log.append(f"stop {self.name}")

    def start(self) -> str:
        self.log.append(f"start {self.name}")
        return ""


@pytest.fixture
def root(tmp_path, monkeypatch) -> Path:
    """Two instances that shared their kitchen some time ago; Sam's older plan names her former recipes."""
    root = tmp_path / "root"
    monkeypatch.setenv("JARVIS_ROOT", str(root))
    for n in NAMES:
        (root / "instances" / n / "data").mkdir(parents=True)
        (root / "instances" / n / "config.yaml").write_text(f"mealplan: {{enabled: {n == 'alex'}}}\n")
    registry.save([Instance("alex", 8787, person="Alex"), Instance("sam", 8788, person="Sam")], root)

    def kitchen(db: Path, *titles: str) -> None:
        st = KitchenStore(db)
        for t in titles:
            st.recipe_add(t, [{"name": f"For {t}", "qty": 1}])
        st.close()

    kitchen(root / "shared/kitchen/kitchen.db", "Soup", "Pasta", "Curry")
    kitchen(root / "instances/sam/data/kitchen.db.pre-share", "Curry", "Gran's stew")
    (root / "backups").mkdir()
    (root / "backups" / "share-kitchen-20990101-000000.tar.gz").write_bytes(b"")
    _own(root / "instances/alex/data/mealplan.db", week(1, 2))
    _own(root / "instances/sam/data/mealplan.db", week(1, 2, 2))
    return root


def _run(root: Path, log: list[str], out: list[str], **kw: Any) -> int:
    return share.run(
        "mealplan", list(NAMES), root, service=lambda n: FakeService(log, n), echo=out.append,
        **{"do_apply": False, "restart": True, **kw},
    )  # fmt: skip


def test_share_mealplan_dry_run_backup_apply(root):
    log: list[str] = []
    out: list[str] = []
    assert _run(root, log, out) == 2 and "shared kitchen" in out[0]  # the kitchen comes first
    registry.save(registry.load(root), root, shared={"kitchen": list(NAMES)})
    out.clear()
    assert _run(root, log, out) == 0 and log == []
    text = "\n".join(out)
    assert "dry run" in text and "differently: 2" in text and "kept by name): 2" in text
    assert "sam: mealplan.enabled is not on" in text and "stew" not in text
    assert not (root / "shared/mealplan").exists()
    assert _run(root, log, out, restart=False, do_apply=True) == 1  # both must be stopped

    assert _run(root, log, out, do_apply=True) == 0
    assert log == ["stop alex", "stop sam", "start alex", "start sam"]
    assert registry.load_shared(root)["mealplan"] == list(NAMES)
    tar = next((root / "backups").glob("share-mealplan-*.tar.gz"))
    with tarfile.open(tar) as t:
        assert {"instances/alex/data/mealplan.db", "instances/sam/data/mealplan.db"} <= set(t.getnames())
    for n in NAMES:
        data = root / "instances" / n / "data"
        assert not (data / "mealplan.db").exists() and (data / "mealplan.db.pre-share").exists()
    st = MealPlanStore(root / "shared/mealplan/mealplan.db", "alex", "sam")
    days = st.get(WEEK).days
    # Sam's recipe 1 was "Curry" in her old kitchen (now 3); her stew is not in the shared one: kept by name
    assert {days[0].recipe_id, days[0].options[0]["day"]["recipe_id"]} == {1, 3}
    assert days[1].recipe_id == 2 and "Gran's stew" in days[1].options[0]["day"]["reasons"][0]
    assert "Gran's stew" in days[2].reasons[0]
    st.close()


def test_a_failed_merge_starts_the_instances_again(root, monkeypatch):
    registry.save(registry.load(root), root, shared={"kitchen": list(NAMES)})

    def boom(*_a: Any, dry_run: bool) -> Any:
        if dry_run:
            return SimpleNamespace(lines=lambda: [])
        raise RuntimeError("no")

    monkeypatch.setattr(share, "run_mealplan_merge", boom)
    log: list[str] = []
    assert _run(root, log, [], do_apply=True) == 1
    assert log[-2:] == ["start alex", "start sam"]
    assert (root / "instances/sam/data/mealplan.db").exists() and "mealplan" not in registry.load_shared(root)


def test_the_feature_opens_the_shared_plan_only_with_a_shared_kitchen(root):
    def build(n: str) -> MealPlanFeature:
        base = root / "instances" / n
        st = KitchenStore(root / "shared/kitchen/kitchen.db")
        settings = SimpleNamespace(base_dir=base, instance=SimpleNamespace(managed=True, person=NAMES[n]))
        f = MealPlanFeature()
        ctx = FeatureContext(settings, {}, base / "data", services={"kitchen": KitchenService(st)})
        assert f.build(ctx, MealPlanConfig(enabled=True)) is not None
        return f

    registry.save(registry.load(root), root, shared={"mealplan": list(NAMES)})
    assert not build("alex").svc.store.shared
    registry.save(registry.load(root), root, shared={"mealplan": list(NAMES), "kitchen": list(NAMES)})
    a, b = build("alex"), build("sam")
    a.svc.store.save(week(1))
    assert day(b.svc, DATES[0])["cook_name"] == "Alex" and b.svc.view(b.svc.plan_for(DATES[0]))["shared"]


# ---- interrupted, run again, taken back ------------------------------------------------------------


def _dinners(db: Path) -> dict[str, set[str]]:
    """Per evening every dinner in the plan, shown or waiting as an option."""
    con = sqlite3.connect(db)
    out: dict[str, set[str]] = {}
    for (raw,) in con.execute("SELECT days FROM plans"):
        for d in json.loads(raw):
            for x in (d, *(o["day"] for o in d.get("options") or [])):
                if x["kind"] != "free" or x["reasons"]:
                    out.setdefault(d["date"], set()).add(f"{x['kind']} {x['recipe_id']} {x['reasons'][:1]}")
    con.close()
    return out


def _bytes(root: Path) -> dict[str, bytes]:
    """Without SQLite's -shm/-wal: a reader of a WAL file may leave empty ones."""
    files = [f for f in root.rglob("*") if f.is_file() and not f.name.endswith(("-shm", "-wal"))]
    return {str(f.relative_to(root)): f.read_bytes() for f in files}


def test_the_dry_run_writes_nothing(root):
    registry.save(registry.load(root), root, shared={"kitchen": list(NAMES)})
    before = _bytes(root)
    out: list[str] = []
    assert _run(root, [], out) == 0 and "dry run" in out[-1]
    assert _bytes(root) == before


@pytest.mark.parametrize("step", ["in the merge", "at the entry", "first rename", "second rename"])
def test_interrupted_and_run_again_loses_nothing(root, monkeypatch, step):
    registry.save(registry.load(root), root, shared={"kitchen": list(NAMES)})
    target = root / "shared/mealplan/mealplan.db"
    left = {"first rename": 0, "second rename": 1}.get(step, 99)
    with monkeypatch.context() as m:
        if step == "in the merge":
            m.setattr(MealPlanStore, "mark_posted", _die)
            m.setattr(MealPlanStore, "set_meta", _die)
        elif step == "at the entry":
            m.setattr(share, "save", _die)
        else:
            real, calls = share._free_name, []

            def free(f: Path) -> Path:
                calls.append(f)
                return _die() if len(calls) > left else real(f)

            m.setattr(share, "_free_name", free)
        log: list[str] = []
        assert _run(root, log, [], do_apply=True) == 1
        assert log[-2:] == ["start alex", "start sam"]  # they run again whatever happened
    shared = "mealplan" in registry.load_shared(root)
    assert shared == ("rename" in step)
    if step == "in the merge":
        st = MealPlanStore(target)
        assert st.weeks() == []
        st.close()
    if not shared:  # both still have their own plan, untouched
        assert all((root / "instances" / n / "data/mealplan.db").is_file() for n in NAMES)
    assert next((root / "backups").glob("share-mealplan-*")).stat().st_mode & 0o077 == 0

    assert _run(root, [], [], do_apply=True) == 0
    got = _dinners(target)
    assert {k: len(v) for k, v in got.items()} == {DATES[0]: 2, DATES[1]: 2, DATES[2]: 1}
    con = sqlite3.connect(target)
    options = [d["options"] for d in json.loads(con.execute("SELECT days FROM plans").fetchone()[0])]
    assert [len(o) for o in options] == [1, 1, 0, 0, 0, 0, 0]  # nothing twice
    assert con.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    con.close()
    for n in NAMES:
        data = root / "instances" / n / "data"
        assert not (data / "mealplan.db").exists() and (data / "mealplan.db.pre-share").exists()


def _die(*_a: Any, **_k: Any) -> Any:
    raise OSError("the machine went away")


def test_a_killed_merge_leaves_the_target_as_it_was(tmp_path):
    """A real kill (no exception, no rollback by Python) in the middle of the transaction."""
    a, b = _own(tmp_path / "a.db", week(1)), _own(tmp_path / "b.db", week(2))
    code = textwrap.dedent("""
        import os, sys
        from pathlib import Path
        from personal_claude_assistant.mealplan import merge as m
        m.MealPlanStore.set_meta = lambda *a: os._exit(9)  # written, not committed
        a, b, t = map(Path, sys.argv[1:])
        m.merge([m.Source("alex", a, "sam"), m.Source("sam", b, "alex")], t, dry_run=False)
    """)
    t = tmp_path / "t.db"
    assert subprocess.run([sys.executable, "-c", code, str(a), str(b), str(t)]).returncode == 9
    st = MealPlanStore(t, "alex", "sam")
    assert st.weeks() == []
    st.close()
    merge([Source("alex", a, "sam"), Source("sam", b, "alex")], t, dry_run=False)
    assert len(_dinners(t)[DATES[0]]) == 2


def test_going_back_to_two_plans_and_sharing_again(root):
    """The steps of docs/instances.md, "Going back"."""
    registry.save(registry.load(root), root, shared={"kitchen": list(NAMES)})
    own = {n: _dinners(root / "instances" / n / "data/mealplan.db") for n in NAMES}
    assert _run(root, [], [], do_apply=True) == 0
    shared_db = root / "shared/mealplan/mealplan.db"
    st = MealPlanStore(shared_db, "alex", "sam")
    p = st.get(WEEK)
    p.days[6] = Day(DATES[6], "out", cook="out")  # planned while the plan was shared
    st.save(p)
    st.close()

    registry.save(registry.load(root), root, shared={"kitchen": list(NAMES)})
    for n in NAMES:
        data = root / "instances" / n / "data"
        (data / "mealplan.db.pre-share").rename(data / "mealplan.db")
        assert _dinners(data / "mealplan.db") == own[n]
    assert DATES[6] in _dinners(shared_db)  # what was planned meanwhile is still in the shared file

    st = MealPlanStore(root / "instances/sam/data/mealplan.db")
    p = st.get(WEEK)
    p.days[4] = Day(DATES[4], "recipe", 2)
    st.save(p)
    st.close()
    assert _run(root, [], [], do_apply=True) == 0
    assert {DATES[0], DATES[4], DATES[6]} <= set(_dinners(shared_db))


def test_a_damaged_plan_is_said_and_nothing_changes(root):
    registry.save(registry.load(root), root, shared={"kitchen": list(NAMES)})
    (root / "instances/sam/data/mealplan.db").write_bytes(b"not a database, but long enough to be one" * 40)
    before = _bytes(root)
    out: list[str] = []
    assert _run(root, [], out, do_apply=True) == 1 and "nothing was changed" in out[-1]
    assert _bytes(root) == before


def test_the_answer_for_older_apps_keeps_every_field(pair):
    """Apps up to 0.8.7 read these; the shared plan only adds fields."""
    pair.alex.store.save(week(1, 2, "out", status="accepted"))
    v = pair.sam.view(pair.sam.current())
    assert {"week", "end", "status", "days", "missing", "missing_open", "budget", "short_by", "hint",
            "partner", "can_ask", "asks_left"} <= set(v)  # fmt: skip
    d = v["days"][0]
    assert {"date", "weekday", "kind", "recipe", "cook", "cook_name", "quick", "reasons", "partner", "cooked",
            "leftovers_of", "servings", "missing", "missing_count"} <= set(d)  # fmt: skip
    assert {x["cook"] for x in v["days"]} <= {"admin", "partner", "together", "out"}
