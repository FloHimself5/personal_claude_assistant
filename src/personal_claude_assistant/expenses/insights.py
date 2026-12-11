# ruff: noqa: E501
"""Glue between the analysis layer and the surfaces (tools, `/money`, dashboard, app API): resolves names to
filters, renders compact text tables (capped, with a "more" hint) and runs the local re-categorisation."""

from __future__ import annotations

from datetime import date
from typing import Any

from . import analysis
from .analysis import Filters
from .categories import categorize, is_weak
from .periods import parse_period
from .service import ExpenseService, money, parse_cents

MODEL_ROWS = 50
RECAT_SAMPLE = 8


def resolve_member_any(svc: ExpenseService, name: str) -> str:
    """A member key from any group (ledgers span archived groups too)."""
    n = name.strip().casefold()
    if n in ("me", "i", "ich", "mich", "mir", "myself"):
        return svc.me
    for g in svc.store.groups(True):
        for k, d in svc.store.members(g["id"]):
            if n in (k.casefold(), d.casefold()):
                return k
    raise LookupError(f"{name!r} is not a member of any group")


def make_filters(
    svc: ExpenseService,
    *,
    group: str | None = None,
    period: str | None = None,
    since: str | None = None,
    until: str | None = None,
    category: str | None = None,
    payer: str | None = None,
    member: str | bool | None = None,
    text: str | None = None,
    min_amount: Any = None,
    max_amount: Any = None,
    type: str | None = None,
    currency: str | None = None,
) -> Filters:
    gid = None if not group or group.casefold() in ("all", "*") else svc.group(group)["id"]
    if period:
        p = parse_period(period, svc.today())
        if p is None:
            raise ValueError(
                f"I do not understand the period {period!r} (try 2025, last month, this year, jan-mar)"
            )
        since, until = since or p[0], until or p[1]
    for label, v in (("since", since), ("until", until)):
        if v:
            try:
                date.fromisoformat(v)
            except ValueError:
                raise ValueError(f"{label} must be YYYY-MM-DD") from None
    mem = ""
    if member is True:
        mem = svc.me
    elif member:
        mem = resolve_member_any(svc, str(member))
    return Filters(
        group=gid, since=since or "", until=until or "", category=(category or "").strip(),
        payer=resolve_member_any(svc, payer) if payer else "", text=(text or "").strip(),
        min_cents=None if min_amount in (None, "") else parse_cents(min_amount),
        max_cents=None if max_amount in (None, "") else parse_cents(max_amount),
        type=(type or "").strip().casefold(), member=mem, currency=currency or "",
    )  # fmt: skip


def name_of(svc: ExpenseService, key: str) -> str:
    for g in svc.store.groups(True):
        for k, d in svc.store.members(g["id"]):
            if k == key:
                return d
    return key


# -- text tables ---------------------------------------------------------------------------------
def _clip(s: str, n: int) -> str:
    s = " ".join(s.split())
    return s if len(s) <= n else s[: n - 1] + "…"


def entries_table(svc: ExpenseService, page: dict[str, Any]) -> str:
    if not page["rows"]:
        return "No matching entries."
    lines = [
        f"{r['id'][:8]} {r['date']} | {_clip(r['description'], 36)} | {r['category']} | {name_of(svc, r['payer'])} | "
        f"{money(r['value'], r['currency'])}"
        for r in page["rows"]
    ]
    tot = ", ".join(f"{money(t['cents'], t['currency'])} in {t['count']}" for t in page["totals"])
    if page["more"]:
        lines.append(
            f"... {page['more']} more (offset={page['offset'] + len(page['rows'])} for the next page)"
        )
    return f"{page['total']} match(es); total {tot}\n" + "\n".join(lines)


def aggregate_table(rows: list[dict[str, Any]], metric: str = "sum", limit: int = MODEL_ROWS) -> str:
    if not rows:
        return "No matching entries."
    lines = []
    for r in rows[:limit]:
        val = str(r["count"]) if metric == "count" else money(r["value"], r["currency"])
        extra = f" ({r['count']}x, {r['share_pct']}%)" if metric != "count" and "share_pct" in r else ""
        lines.append(f"{_clip(r['key'], 40)} | {val}{extra}")
    if len(rows) > limit:
        lines.append(f"... {len(rows) - limit} more rows (narrow the filter)")
    return "\n".join(lines)


def recurring_table(rows: list[dict[str, Any]], limit: int = MODEL_ROWS) -> str:
    if not rows:
        return "No description repeats often enough."
    lines = [
        f"{_clip(r['key'], 34)} | {r['count']}x {r['cadence']} | avg {money(r['avg_cents'], r['currency'])} | total "
        f"{money(r['sum_cents'], r['currency'])} | {r['first']}..{r['last']}"
        for r in rows[:limit]
    ]
    if len(rows) > limit:
        lines.append(f"... {len(rows) - limit} more")
    return "\n".join(lines)


def mom_table(rows: list[dict[str, Any]], limit: int = 36) -> str:
    out = []
    for r in rows[-limit:]:
        d = ""
        if r["delta_cents"] is not None:
            sign = "+" if r["delta_cents"] >= 0 else ""
            d = f" ({sign}{money(r['delta_cents'], r['currency'])}"
            d += f", {r['delta_pct']:+}%)" if r["delta_pct"] is not None else ")"
        out.append(f"{r['month']} | {money(r['sum_cents'], r['currency'])}{d}")
    return "\n".join(out) or "No matching entries."


def persons_table(svc: ExpenseService, rows: list[dict[str, Any]]) -> str:
    return (
        "\n".join(
            f"{name_of(svc, r['member'])} | paid {money(r['paid_cents'], r['currency'])} | consumed "
            f"{money(r['consumed_cents'], r['currency'])} | net {money(r['net_cents'], r['currency'])}"
            for r in rows
        )
        or "No matching entries."
    )


# -- re-categorisation -----------------------------------------------------------------------------
def recategorize_plan(
    svc: ExpenseService, group: str | None = None, include: tuple[str, ...] = ()
) -> list[dict[str, Any]]:
    """Entries in a weak category ("other"/empty, plus any ``include`` categories) where the local keyword rules
    are confident about another one: [{id, description, old, new}]. Nothing is written."""
    gid = None if not group or group.casefold() == "all" else svc.group(group)["id"]
    inc = {c.casefold() for c in include}
    q = "SELECT id, description, category FROM entries WHERE deleted_at IS NULL" + (
        " AND group_id=?" if gid else ""
    )
    out = []
    for r in svc.store._db.execute(q, (gid,) if gid else ()).fetchall():
        if not (is_weak(r["category"]) or r["category"].casefold() in inc):
            continue
        cat, sure = categorize(r["description"], svc.category_rules, svc.extra_words)
        if sure and cat != "other" and cat != r["category"]:
            out.append({"id": r["id"], "description": r["description"], "old": r["category"], "new": cat})
    return out


def recat_summary(plan: list[dict[str, Any]], applied: bool) -> str:
    if not plan:
        return "Nothing to re-categorise."
    by_new: dict[str, int] = {}
    for p in plan:
        by_new[p["new"]] = by_new.get(p["new"], 0) + 1
    lines = [f"{len(plan)} entr{'y' if len(plan) == 1 else 'ies'} {'moved' if applied else 'would move'}:"]
    lines += [f"- {c}: {n}" for c, n in sorted(by_new.items(), key=lambda x: -x[1])]
    if not applied:
        lines += [
            f"  e.g. {p['id'][:8]} {_clip(p['description'], 30)}: {p['old']} -> {p['new']}"
            for p in plan[:RECAT_SAMPLE]
        ]
        lines.append("Apply with: /money recategorize apply")
    return "\n".join(lines)


def set_category(svc: ExpenseService, ids: list[str], category: str, who: str | None = None) -> int:
    """Set the category on entries (one 'edit' event each so `undo` works; quiet: no notices to the others)."""
    category = " ".join(category.split()).casefold()
    if not category:
        raise ValueError("a category is needed")
    n = 0
    for ref in ids:
        e = svc.get(ref)
        if e["deleted_at"] is not None or e["category"] == category:
            continue
        old = svc._snap(e)
        svc.store.replace_entry(e["id"], {"category": category, "updated_at": svc.clock()}, None)
        out = svc.store.entry(e["id"]) or e
        svc.store.add_event(who or svc.me, e["id"], "edit", old, svc._snap(out), svc.clock())
        n += 1
    return n


def apply_recategorize(svc: ExpenseService, plan: list[dict[str, Any]]) -> int:
    return sum(set_category(svc, [p["id"]], p["new"]) for p in plan)


def find_entries(
    svc: ExpenseService, pattern: str, group: str | None = None, category: str = ""
) -> list[dict[str, Any]]:
    f = make_filters(svc, group=group, text=pattern, category=category or None, type="any")
    return analysis.query_entries(svc.store, f, "date", True, analysis.MAX_ROWS)["rows"]


def inbox_items(svc: ExpenseService, limit: int = 200) -> list[dict[str, Any]]:
    """Money that needs the user's action (action inbox): a settle-up transfer the user owes, and entries
    still in a weak category ("other"/empty). Counts only; the Money tab does the work."""
    out: list[dict[str, Any]] = []
    try:
        for cur, plan in svc.settle_plan().items():
            for tr in plan:
                if tr.payer == svc.me:
                    to = svc.display(svc.group()["id"], tr.receiver)
                    out.append(
                        {
                            "id": f"money:settle:{cur}:{tr.receiver}",
                            "kind": "money",
                            "title": f"Settle up: pay {to} {money(tr.cents, cur)}",
                            "body": "",
                            "open": "money",
                            "open_action": "settle",
                            "fp": f"{cur}:{tr.receiver}:{tr.cents}",  # a changed amount brings it back
                        }
                    )
    except (LookupError, ValueError):
        pass
    weak = svc.store._db.execute(
        "SELECT COUNT(*) FROM (SELECT category FROM entries WHERE deleted_at IS NULL AND type != 'transfer' "
        "ORDER BY date DESC LIMIT ?) WHERE category IN ('', 'other')",
        (limit,),
    ).fetchone()[0]
    if weak:
        out.append(
            {
                "id": "money:uncategorized",
                "kind": "money",
                "title": f"{weak} expense{'s' if weak != 1 else ''} without a category",
                "body": "",
                "open": "money",
            }
        )
    return out
