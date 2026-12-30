# ruff: noqa: E501
"""Monthly money report (M30): category totals, top entries and the balance for one month.

* `build_report` collects the numbers locally; `comment_prompt` hands ONLY the category totals to the model
  (two sentences of comment), never descriptions, payers or amounts of single entries.
* `render_pdf` draws the report with Pillow (already a dependency; no PDF library needed) into the library.
* `MonthlyReport` posts a report card on the 1st (deduplicated per month in a small state file; a report that no channel
  took is posted again later, with the comment already written)."""

from __future__ import annotations

import asyncio
import calendar
import json
import logging
from collections.abc import Awaitable, Callable
from datetime import date, datetime
from pathlib import Path
from typing import Any

from ..core.interfaces import Card, CardSection, CardStat
from ..core.notify import NotDelivered
from . import analysis
from .analysis import Filters
from .service import ExpenseService, money, safe_dir

log = logging.getLogger("assistant")

TOP_N = 5
PAGE_W, PAGE_H = 1240, 1754  # A4 at 150 dpi


def previous_month(today: date) -> tuple[int, int]:
    return (today.year - 1, 12) if today.month == 1 else (today.year, today.month - 1)


def build_report(svc: ExpenseService, year: int, month: int, group: str | None = None) -> dict[str, Any]:
    """{label, since, until, currency, total_cents, count, categories[{key, cents, count, pct}], top[{date,
    description, category, cents}], balance} for the group's default currency."""
    g = svc.group(group)
    since = date(year, month, 1).isoformat()
    until = date(year, month, calendar.monthrange(year, month)[1]).isoformat()
    f = Filters(group=g["id"], since=since, until=until, currency=g["default_currency"], type="expense")
    cats = analysis.aggregate(svc.store, f, "category")
    total = sum(c["sum_cents"] for c in cats)
    top = analysis.top_expenses(svc.store, f, TOP_N)
    return {
        "label": f"{calendar.month_name[month]} {year}",
        "month": f"{year:04d}-{month:02d}",
        "group": g["name"],
        "since": since,
        "until": until,
        "currency": g["default_currency"],
        "total_cents": total,
        "count": sum(c["count"] for c in cats),
        "categories": [
            {"key": c["key"], "cents": c["sum_cents"], "count": c["count"], "pct": c.get("share_pct", 0.0)}
            for c in cats
        ],
        "top": [
            {
                "date": r["date"],
                "description": r["description"],
                "category": r["category"],
                "cents": r["value"],
            }
            for r in top
        ],
        "balance": svc.balance_text(g["id"]),
    }


def comment_prompt(report: dict[str, Any]) -> str:
    """Category totals only (no descriptions, no single entries, no names)."""
    cur = report["currency"]
    lines = "\n".join(f"- {c['key']}: {money(c['cents'], cur)}" for c in report["categories"])
    return (
        f"Monthly spending totals for {report['label']} (total {money(report['total_cents'], cur)}):\n{lines}\n\n"
        "Write a comment of exactly two plain sentences on what stands out. No advice lists, no preface."
    )


def card_for(report: dict[str, Any], comment: str = "", url: str = "") -> tuple[str, Card]:
    cur = report["currency"]
    cats = [f"{c['key']}: {money(c['cents'], cur)} ({c['pct']:.0f}%)" for c in report["categories"][:8]]
    text = f"Money {report['label']}: {money(report['total_cents'], cur)} in {report['count']} entries"
    sections = [CardSection("Categories", cats or ["No expenses."])]
    if comment:
        sections.insert(0, CardSection("In short", [comment]))
    card = Card(
        title=f"Money · {report['label']}",
        subtitle=report["group"],
        kind="report",
        header="money report",
        stats=[
            CardStat("total", money(report["total_cents"], cur)),
            CardStat("entries", str(report["count"])),
        ],
        sections=sections,
        url=url,
    )
    return text + ("\n" + comment if comment else ""), card


# ---- PDF (Pillow only) ----------------------------------------------------------------------------


def _font(size: int) -> Any:
    from PIL import ImageFont

    try:
        return ImageFont.load_default(size=size)  # Pillow >= 10.1: scalable built-in font
    except TypeError:  # pragma: no cover - very old Pillow
        return ImageFont.load_default()


def render_pdf(report: dict[str, Any], out: Path) -> Path:
    """One or more A4 pages: title, category table with bars, top entries, balance."""
    from PIL import Image, ImageDraw

    cur = report["currency"]
    pages: list[Image.Image] = []
    state: dict[str, Any] = {}

    def new_page() -> None:
        img = Image.new("RGB", (PAGE_W, PAGE_H), "white")
        pages.append(img)
        state["d"], state["y"] = ImageDraw.Draw(img), 110

    def line(text: str, size: int = 28, gap: int = 14, x: int = 90, fill: str = "#222222") -> None:
        if state["y"] > PAGE_H - 120:
            new_page()
        state["d"].text((x, state["y"]), text, font=_font(size), fill=fill)
        state["y"] += size + gap

    new_page()
    line(f"Money report {report['label']}", 52, 20)
    line(f"{report['group']} · {report['since']} to {report['until']}", 26, 30, fill="#666666")
    line(f"Total {money(report['total_cents'], cur)} in {report['count']} entries", 34, 30)
    line("By category", 34, 16)
    peak = max((c["cents"] for c in report["categories"]), default=0) or 1
    for c in report["categories"]:
        y = state["y"]
        line(f"{c['key']}", 26, 10)
        line(f"{money(c['cents'], cur)}  ({c['pct']:.0f}%)", 26, 10, x=520)
        state["y"] = y + 40
        width = int(300 * max(c["cents"], 0) / peak)
        state["d"].rectangle((820, y + 6, 820 + max(width, 2), y + 26), fill="#3b6ea8")
    state["y"] += 20
    line("Largest entries", 34, 16)
    for r in report["top"]:
        line(f"{r['date']}  {r['description'][:38]}  ·  {r['category']}  ·  {money(r['cents'], cur)}", 24, 10)
    state["y"] += 20
    line("Balance", 34, 16)
    for b in report["balance"].splitlines():
        line(b, 24, 8)
    out.parent.mkdir(parents=True, exist_ok=True)
    pages[0].save(out, "PDF", resolution=150.0, save_all=True, append_images=pages[1:])
    return out


def report_path(svc: ExpenseService, report: dict[str, Any]) -> Path:
    base = (svc.export_dir or Path(".")) / "Finances" / safe_dir(report["group"]) / "reports"
    return base / f"{report['month']}.pdf"


# ---- scheduler ------------------------------------------------------------------------------------

Post = Callable[[str, Card], Awaitable[None]]
"""Raises `NotDelivered` when no channel took the message (held for quiet hours or a digest counts as taken)."""
Comment = Callable[[str], Awaitable[str | None]]


CATCH_UP_DAYS = 7


class MonthlyReport:
    """On the 1st (from `hour` on) the report of the month before: PDF into the library folder + one card."""

    def __init__(
        self,
        svc: ExpenseService,
        post: Post,
        comment: Comment | None,
        state_path: Path,
        hour: int = 8,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.svc, self.post, self.comment, self.state_path, self.hour = svc, post, comment, state_path, hour
        self.clock = clock or (lambda: datetime.now().astimezone())
        self._posted: set[str] = set()
        """Delivered by this process: not again, even when the state file could not be written."""

    def _state(self) -> tuple[set[str], dict[str, str]]:
        """(months done, month -> comment of a report not delivered yet); older files have only "done"."""
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            return set(data.get("done", [])) | self._posted, dict(data.get("pending", {}))
        except (OSError, ValueError):
            return set(self._posted), {}

    def _save(self, done: set[str], pending: dict[str, str]) -> None:
        data: dict[str, Any] = {"done": sorted(done)}
        if pending:
            data["pending"] = pending
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        tmp.replace(self.state_path)

    def due(self, now: datetime) -> tuple[int, int] | None:
        if now.day > CATCH_UP_DAYS or now.hour < self.hour:
            return None
        y, m = previous_month(now.date())
        done, pending = self._state()
        key = f"{y:04d}-{m:02d}"
        if now.day != 1 and key not in pending:  # Jarvis was off on the 1st; only where the month before was
            py, pm = previous_month(date(y, m, 1))  # reported (no surprise report on a new installation)
            if f"{py:04d}-{pm:02d}" not in done | set(pending):
                return None
        return (y, m) if key not in done else None

    async def run_once(self, year: int, month: int) -> bool:
        """Post the month's report; True = delivered. The month is done only then: until the catch-up window
        ends a failed post is tried again, with the comment from the state file."""
        report = build_report(self.svc, year, month)
        key = report["month"]
        done, pending = self._state()
        if not report["count"]:
            self._save(done | {key}, {})
            return False  # nothing was spent: no card, no file
        try:
            render_pdf(report, report_path(self.svc, report))
        except Exception:  # noqa: BLE001 - the card still goes out
            log.exception("expenses: monthly PDF failed")
        comment = pending.get(key, "")
        if key not in pending:
            self._save(done, {key: ""})  # before the model call: never a second one, even after a restart
        if key not in pending and self.comment is not None:
            try:
                comment = " ".join((await self.comment(comment_prompt(report)) or "").split())
            except Exception:  # noqa: BLE001
                log.exception("expenses: monthly comment failed")
            self._save(done, {key: comment})
        text, card = card_for(report, comment)
        try:
            await self.post(text, card)
        except NotDelivered as e:
            log.warning("expenses: monthly report %s not delivered (%s); trying again later", key, e)
            return False
        self._posted.add(key)
        self._save(done | {key}, {})
        return True

    async def run(self, stop: asyncio.Event, every: float = 900.0) -> None:
        while not stop.is_set():
            try:
                if (due := self.due(self.clock())) is not None:
                    await self.run_once(*due)
            except Exception:  # noqa: BLE001
                log.exception("expenses: monthly report failed")
            try:
                await asyncio.wait_for(stop.wait(), every)
            except TimeoutError:
                pass
