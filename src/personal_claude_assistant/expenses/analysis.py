# ruff: noqa: E501
"""Cost analysis over the ledger: filtered/sorted entry queries, aggregates, top spenders, recurring habits,
month-over-month, paid vs consumed. Fixed SQL only (sort/group columns come from whitelists, every value is a
bound parameter); nothing here takes SQL from a caller or the model. Amounts are *signed* cents (income and
refunds negative); transfers (settle-ups) are excluded unless ``type="transfer"`` / ``"any"`` is asked for."""

from __future__ import annotations

import re
import statistics
from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import date
from typing import Any

from .store import SIGNED, ExpenseStore

MAX_ROWS = 200
SORTS = {
    "amount": "value",
    "date": "e.date",
    "category": "e.category",
    "description": "e.description",
    "payer": "e.payer",
}
BYS = ("category", "month", "payer", "weekday", "description")
METRICS = ("sum", "count", "avg")
TYPES = ("expense", "income", "transfer", "any")
WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
SHARE_SQL = (
    "COALESCE((SELECT SUM(a.cents) FROM allocations a WHERE a.entry = e.id AND a.member = :member), 0)"
)


@dataclass(frozen=True)
class Filters:
    """``group`` None = every group incl. archived. ``member`` set = amounts are that member's share."""

    group: str | None = None
    since: str = ""
    until: str = ""
    category: str = ""
    payer: str = ""
    text: str = ""
    min_cents: int | None = None
    max_cents: int | None = None
    type: str = ""
    member: str = ""
    currency: str = ""


def _like(word: str) -> str:
    return "%" + word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _where(f: Filters) -> tuple[str, str, dict[str, Any]]:
    """(where-clause, value expression, params)."""
    value = SHARE_SQL if f.member else SIGNED
    w: list[str] = ["e.deleted_at IS NULL"]
    p: dict[str, Any] = {}
    if f.member:
        p["member"] = f.member
    if f.type and f.type not in TYPES:
        raise ValueError(f"type must be one of {', '.join(TYPES)}")
    if f.type in ("expense", "income", "transfer"):
        w.append("e.type = :type")
        p["type"] = f.type
    elif f.type != "any":
        w.append("e.type != 'transfer'")
    for col, key, op, val in (
        ("e.group_id", "group", "=", f.group),
        ("e.date", "since", ">=", f.since),
        ("e.date", "until", "<=", f.until),
        ("e.category", "category", "=", f.category.casefold() if f.category else ""),
        ("e.payer", "payer", "=", f.payer),
        ("e.currency", "currency", "=", f.currency.upper()),
    ):
        if val:
            w.append(f"{col} {op} :{key}")
            p[key] = val
    for i, word in enumerate(f.text.split()[:6]):
        w.append(f"LOWER(e.description) LIKE :t{i} ESCAPE '\\'")
        p[f"t{i}"] = _like(word.casefold())
    if f.min_cents is not None:
        w.append(f"{value} >= :min")
        p["min"] = int(f.min_cents)
    if f.max_cents is not None:
        w.append(f"{value} <= :max")
        p["max"] = int(f.max_cents)
    return " AND ".join(w), value, p


def query_entries(
    store: ExpenseStore,
    f: Filters,
    sort_by: str = "date",
    desc: bool = True,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    """{rows, total (matching count), totals: [{currency, cents, count}], offset, limit, more}."""
    if sort_by not in SORTS:
        raise ValueError(f"sort_by must be one of {', '.join(SORTS)}")
    where, value, p = _where(f)
    limit = max(1, min(int(limit), MAX_ROWS))
    offset = max(0, int(offset))
    order = f"{SORTS[sort_by]} {'DESC' if desc else 'ASC'}, e.date DESC, e.id"
    db = store._db
    rows = [
        dict(r)
        for r in db.execute(
            f"SELECT e.id, e.group_id, e.date, e.description, e.category, e.type, e.payer, e.currency, "
            f"e.amount_cents, {value} AS value FROM entries e WHERE {where} ORDER BY {order} LIMIT :limit OFFSET :offset",
            {**p, "limit": limit, "offset": offset},
        ).fetchall()
    ]
    totals = [
        {"currency": r["currency"], "cents": int(r["s"]), "count": int(r["n"])}
        for r in db.execute(
            f"SELECT e.currency, SUM({value}) s, COUNT(*) n FROM entries e WHERE {where} GROUP BY e.currency ORDER BY n DESC",
            p,
        ).fetchall()
    ]
    total = sum(t["count"] for t in totals)
    return {
        "rows": rows, "total": total, "totals": totals, "offset": offset, "limit": limit,
        "more": max(0, total - offset - len(rows)),
    }  # fmt: skip


def normalize_description(text: str) -> str:
    """Lower-case, digits/punctuation dropped, spaces collapsed: "Netflix 12/2025" -> "netflix"."""
    return " ".join(re.sub(r"[^a-zäöüß]+", " ", text.casefold()).split())


def _fetch(store: ExpenseStore, f: Filters) -> list[dict[str, Any]]:
    where, value, p = _where(f)
    q = f"SELECT e.date, e.description, e.category, e.payer, e.currency, {value} AS value FROM entries e WHERE {where}"
    return [dict(r) for r in store._db.execute(q, p).fetchall()]


def _bucket(by: str, r: dict[str, Any]) -> str:
    if by == "category":
        return r["category"] or "other"
    if by == "month":
        return r["date"][:7]
    if by == "payer":
        return r["payer"]
    if by == "weekday":
        return WEEKDAYS[date.fromisoformat(r["date"]).weekday()]
    return normalize_description(r["description"]) or "(none)"


def aggregate(
    store: ExpenseStore, f: Filters, by: str = "category", metric: str = "sum"
) -> list[dict[str, Any]]:
    """Rows {key, currency, sum_cents, count, avg_cents, value, share_pct}; ``value`` is the chosen metric (sum/avg
    in cents, count as number). Sorted by month/weekday order, else by value descending."""
    if by == "description_normalized":
        by = "description"
    if by not in BYS:
        raise ValueError(f"by must be one of {', '.join(BYS)}, description_normalized")
    if metric not in METRICS:
        raise ValueError(f"metric must be one of {', '.join(METRICS)}")
    acc: dict[tuple[str, str], list[int]] = defaultdict(lambda: [0, 0])
    for r in _fetch(store, f):
        a = acc[(_bucket(by, r), r["currency"])]
        a[0] += int(r["value"])
        a[1] += 1
    out = []
    for (key, cur), (s, n) in acc.items():
        avg = round(s / n) if n else 0
        out.append({"key": key, "currency": cur, "sum_cents": s, "count": n, "avg_cents": avg,
                    "value": {"sum": s, "count": n, "avg": avg}[metric]})  # fmt: skip
    for cur in {r["currency"] for r in out}:
        tot = sum(r["sum_cents"] for r in out if r["currency"] == cur)
        for r in out:
            if r["currency"] == cur:
                r["share_pct"] = round(100 * r["sum_cents"] / tot, 1) if tot > 0 else 0.0
    if by == "month":
        out.sort(key=lambda r: (r["key"], r["currency"]))
    elif by == "weekday":
        out.sort(key=lambda r: (WEEKDAYS.index(r["key"]), r["currency"]))
    else:
        out.sort(key=lambda r: (-r["value"], r["key"]))
    return out


def top_expenses(store: ExpenseStore, f: Filters, n: int = 10) -> list[dict[str, Any]]:
    return query_entries(store, f, "amount", True, min(max(1, n), MAX_ROWS))["rows"]


def month_over_month(store: ExpenseStore, f: Filters) -> list[dict[str, Any]]:
    """Per month and currency: sum, delta to the previous listed month (cents and percent)."""
    rows = aggregate(store, f, "month")
    prev: dict[str, int] = {}
    out = []
    for r in rows:
        cur = r["currency"]
        before = prev.get(cur)
        delta = None if before is None else r["sum_cents"] - before
        pct = None if not before or before <= 0 or delta is None else round(100 * delta / before, 1)
        out.append({"month": r["key"], "currency": cur, "sum_cents": r["sum_cents"], "count": r["count"],
                    "delta_cents": delta, "delta_pct": pct})  # fmt: skip
        prev[cur] = r["sum_cents"]
    return out


def _cadence(days: list[date]) -> str:
    if len(days) < 2:
        return "habit"
    gaps = [(b - a).days for a, b in zip(days, days[1:], strict=False) if (b - a).days > 0]
    if not gaps:
        return "habit"
    g = statistics.median(gaps)
    for name, lo, hi in (("weekly", 5, 9), ("monthly", 25, 35), ("quarterly", 80, 100), ("yearly", 350, 380)):
        if lo <= g <= hi:
            return name
    return "habit"


def recurring_like(
    store: ExpenseStore, f: Filters, min_count: int = 3, limit: int = 50
) -> list[dict[str, Any]]:
    """Same normalised description >= ``min_count`` times: subscriptions and habits, biggest total first."""
    groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for r in _fetch(store, f):
        if key := normalize_description(r["description"]):
            groups[(key, r["currency"])].append(r)
    out = []
    for (key, cur), rows in groups.items():
        if len(rows) < max(2, min_count):
            continue
        days = sorted(date.fromisoformat(r["date"]) for r in rows)
        total = sum(int(r["value"]) for r in rows)
        out.append({
            "key": key, "currency": cur, "count": len(rows), "sum_cents": total, "avg_cents": round(total / len(rows)),
            "first": days[0].isoformat(), "last": days[-1].isoformat(), "months": len({d.strftime("%Y-%m") for d in days}),
            "cadence": _cadence(days),
            "min_cents": min(int(r["value"]) for r in rows), "max_cents": max(int(r["value"]) for r in rows),
        })  # fmt: skip
    out.sort(key=lambda r: (-r["sum_cents"], r["key"]))
    return out[: max(1, limit)]


def paid_vs_consumed(store: ExpenseStore, f: Filters) -> list[dict[str, Any]]:
    """Per member and currency: paid (as payer), consumed (their allocations), net = paid - consumed."""
    f = replace(f, member="")
    where, _value, p = _where(f)
    db = store._db
    acc: dict[tuple[str, str], list[int]] = defaultdict(lambda: [0, 0])
    for r in db.execute(
        f"SELECT e.payer m, e.currency c, SUM({SIGNED}) s FROM entries e WHERE {where} GROUP BY e.payer, e.currency",
        p,
    ).fetchall():
        acc[(r["m"], r["c"])][0] += int(r["s"])
    for r in db.execute(
        f"SELECT a.member m, e.currency c, SUM(a.cents) s FROM entries e JOIN allocations a ON a.entry = e.id "
        f"WHERE {where} GROUP BY a.member, e.currency",
        p,
    ).fetchall():
        acc[(r["m"], r["c"])][1] += int(r["s"])
    return [
        {"member": m, "currency": c, "paid_cents": paid, "consumed_cents": used, "net_cents": paid - used}
        for (m, c), (paid, used) in sorted(acc.items())
    ]


def monthly_matrix(store: ExpenseStore, f: Filters) -> list[tuple[str, int]]:
    """(month, sum) for the main currency of the filter (used for charts)."""
    rows = aggregate(store, f, "month")
    if not rows:
        return []
    cur = max(
        {r["currency"] for r in rows}, key=lambda c: sum(r["count"] for r in rows if r["currency"] == c)
    )
    return [(r["key"], r["sum_cents"]) for r in rows if r["currency"] == cur]
