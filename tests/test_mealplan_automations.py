"""Meal plan automations (A02 accepted plan fills the list, A03 use it up swap): trigger -> propose -> do ->
undo, dedupe, levels. Fakes only."""

from datetime import date

import pytest
from fakes import Clock as TClock
from fakes import FakeNotify
from test_mealplan import at, env  # noqa: F401  (the env fixture)

from personal_claude_assistant.core import actions as act
from personal_claude_assistant.core.autonomy import Policy, unregister_kind
from personal_claude_assistant.core.autonomy_service import Autonomy, set_autonomy
from personal_claude_assistant.core.donelog import DoneLog
from personal_claude_assistant.mealplan.automations import auto_fill
from personal_claude_assistant.mealplan.automations import register as register_automations

FILL = "mealplan.shopping_fill"
SWAP = "mealplan.use_it_up_swap"


@pytest.fixture
def auto(env):  # noqa: F811
    svc = env[0]
    act.set_registry(act.ActionRegistry(clock=TClock()))
    register_automations(svc)
    notify = FakeNotify()
    a = Autonomy(Policy(), DoneLog(clock=TClock()), notify)
    set_autonomy(a)
    a.notify_ = notify
    yield a
    set_autonomy(None)
    act.set_registry(None)
    unregister_kind(FILL)
    unregister_kind(SWAP)


async def test_accept_fills_list_tell_dedupes_and_undoes(env, auto):  # noqa: F811
    svc, posts, *_ = env
    svc.kstore.shopping_add("Feta", 150, "g")  # already on the list: not added twice
    plan = await svc.propose()
    await svc.post_plan(plan)
    await posts.posts[-1]["actions"]["Accept"]()
    assert svc.store.get(plan.week).status == "accepted"
    assert not any(p.get("card") and p["card"].title.startswith("Add ") for p in posts.posts)
    assert len(auto.notify_.sent) == 1  # one grouped tell line
    text, actions, _ = auto.notify_.sent[0]
    assert text.startswith("Meal plan accepted:") and "Undo" in actions
    assert len(svc.kstore.shopping()) > 1
    row = auto.log.recent(1)[0]
    assert row["kind"] == FILL and row["level"] == "tell" and row["state"] == "done"
    assert await auto.undo(row["id"]) == "undone"
    assert {i.text for i in svc.kstore.shopping()} == {"Feta"}  # only the batch went away


async def test_accept_fill_ask_level_then_off_falls_back(env, auto):  # noqa: F811
    svc, posts, *_ = env
    auto.policy.levels[FILL] = "ask"
    plan = await svc.propose()
    await svc.post_plan(plan)
    await posts.posts[-1]["actions"]["Accept"]()
    assert len(svc.kstore.shopping()) == 0  # nothing until the tap
    pending = auto.log.pending()
    assert pending[0]["kind"] == FILL and "Do it" in auto.notify_.sent[0][1]
    assert await auto.approve(pending[0]["id"]) == "done"
    assert len(svc.kstore.shopping()) > 0
    auto.policy.levels[FILL] = "off"  # off means off: no auto-add and no confirm card
    assert await auto_fill(svc, svc.store.get(plan.week)) is True
    auto.policy.enabled = False  # autonomy.enabled false: the plan's own confirm card stays the fallback
    assert await auto_fill(svc, svc.store.get(plan.week)) is False


async def _tuesday_plan(svc, clock):
    """Accepted plan, tonight (Tue 15th 10:00) = Lentil dal; the spinach recipe is not planned."""
    clock.now = at(date(2026, 12, 15), 10)
    plan = await svc.propose(date(2026, 12, 14))
    by_title = {r.title: r.id for r in svc.kstore.recipes()}
    for d in plan.days:
        if d.recipe_id == by_title["Spinach pasta"]:
            svc.set_recipe(d.date, by_title["Curry"])
    svc.set_recipe("2026-12-15", by_title["Lentil dal"])
    svc.accept(svc.store.get(plan.week))
    return svc.store.get(plan.week), by_title


async def test_use_it_up_swap_ask_do_undo(env, auto):  # noqa: F811
    svc, _, clock, *_ = env
    plan, ids = await _tuesday_plan(svc, clock)
    assert await svc.use_it_up(clock.now) is True
    assert auto.log.pending()[0]["kind"] == SWAP
    assert svc.store.get(plan.week).day("2026-12-15").recipe_id == ids["Lentil dal"]  # nothing yet
    assert any("Spinach" in t and "Spinach pasta" in t for t, *_ in auto.notify_.sent)
    assert await svc.use_it_up(clock.now) is False  # once a day
    rid = auto.log.pending()[0]["id"]
    assert await auto.approve(rid) == "done"
    assert svc.store.get(plan.week).day("2026-12-15").recipe_id == ids["Spinach pasta"]
    assert await auto.undo(rid) == "undone"
    assert svc.store.get(plan.week).day("2026-12-15").recipe_id == ids["Lentil dal"]


async def test_use_it_up_skip_keeps_and_guards(env, auto):  # noqa: F811
    svc, _, clock, *_ = env
    plan, ids = await _tuesday_plan(svc, clock)
    await svc.use_it_up(clock.now)
    assert await auto.deny(auto.log.pending()[0]["id"]) == "denied"
    assert svc.store.get(plan.week).day("2026-12-15").recipe_id == ids["Lentil dal"]
    svc.store.set_meta("useitup_on", "")  # tonight already uses the expiring spinach: no proposal
    svc.set_recipe("2026-12-15", ids["Spinach pasta"])
    assert await svc.use_it_up(clock.now) is False
    svc.store.set_meta("useitup_on", "")  # night time: no look
    svc.set_recipe("2026-12-15", ids["Lentil dal"])
    assert await svc.use_it_up(at(date(2026, 12, 15), 22)) is False
    auto.policy.levels[SWAP] = "off"  # level respected
    assert await svc.use_it_up(clock.now) is False
