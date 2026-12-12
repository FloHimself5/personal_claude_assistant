"""Brief collectors for parcels and money, and the chat tool for the section switches."""

from __future__ import annotations

from datetime import date

from test_brief import prefs as make_prefs
from test_routines import make_ctx

from personal_claude_assistant.mail_auto.store import AutoStore
from personal_claude_assistant.routines.brief_collectors import contract_lines, money, parcel_lines, parcels
from personal_claude_assistant.routines.brief_tools import briefing_sections
from personal_claude_assistant.routines.collectors import KINDS

TODAY = date(2026, 3, 10)


class FakeMailAuto:
    def __init__(self, store: AutoStore) -> None:
        self.store = store

    def expire(self) -> int:
        return 0


def _row(shop: str, expected: str) -> dict:
    return {"key": shop, "shop": shop, "expected": expected, "created": "2026-03-01"}


def test_parcel_lines_order_and_cap():
    rows = [
        _row("Undated", ""),
        _row("Later", "2026-03-12"),
        _row("Tomorrow", "2026-03-11"),
        _row("Today", "2026-03-10"),
        _row("Last", "2026-03-20"),
        _row("Extra", "2026-03-25"),
    ]
    lines = parcel_lines(rows, TODAY)
    assert lines[0] == "Today — arrives today"
    assert lines[1] == "Tomorrow — arrives tomorrow"
    assert lines[2] == "Later — arrives Thu 12."
    assert lines[3] == "Last — arrives Fri 20."
    assert lines[4] == "and 2 more"
    assert parcel_lines([_row("X", "")], TODAY) == ["X — expected date unknown"]


async def test_parcels_collector(tmp_path):
    store = AutoStore()
    store.put_delivery("a", "Shop", "2026-03-10", "2026-03-09")
    ctx = make_ctx(tmp_path, extra={"mail_auto": FakeMailAuto(store)})
    assert await parcels(ctx, "briefing") == ["Shop — arrives today"]
    assert await parcels(make_ctx(tmp_path), "briefing") is None  # mail_auto off
    empty = make_ctx(tmp_path, extra={"mail_auto": FakeMailAuto(AutoStore())})
    assert await parcels(empty, "briefing") is None


def _view(name: str, left: int | None, **kw) -> dict:
    return {"name": name, "days_left": left, "notice_by": "2026-03-20" if left is not None else None, **kw}


class FakeContracts:
    def __init__(self, views: list[dict]) -> None:
        self._v = views

    def views(self) -> list[dict]:
        return self._v


async def test_money_alerts(tmp_path):
    views = [_view(f"C{i}", i + 1) for i in range(5)]
    views += [_view("Far", 90), _view("Gone", 3, cancelled_for="2026-04-01"), _view("None", None)]
    ctx = make_ctx(tmp_path, extra={"contracts": FakeContracts(views)})
    lines = await money(ctx, "briefing")
    assert len(lines) == 3 and lines[0].startswith("Cancel C0") and "in 1 days" not in lines[0]
    assert contract_lines([_view("Far", 90)]) == []
    assert await money(make_ctx(tmp_path), "briefing") is None
    assert await money(make_ctx(tmp_path, extra={"contracts": FakeContracts([])}), "briefing") is None


def test_collectors_registered_in_briefing():
    assert {"parcels", "money"} <= set(KINDS["briefing"])


def test_chat_switch_tool(tmp_path):
    prefs = make_prefs(tmp_path)
    out = briefing_sections(prefs, None, {})
    assert "money (Money): on" in out and "chat (Chat message): off" in out
    out = briefing_sections(prefs, None, {"set": {"money": False, "chat": True}})
    assert "money (Money): off" in out and "chat (Chat message): on" in out
    assert "weather (Weather): on" in briefing_sections(prefs, {"weather": False}, {"set": {"weather": True}})
    assert briefing_sections(prefs, None, {"set": {"bogus": True}}).startswith("Error")
