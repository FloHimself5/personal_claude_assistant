"""Pure contract maths: monthly cost of an amount, the current term end and the last day to give notice.

Conventions: a contract starting on day D with a minimum term of N months first ends on D + N months (the
same day; shorter months clamp). After the minimum term it renews: ``monthly`` (month by month), ``yearly``
(a year at a time) or ``none`` (it simply ends). Without a minimum term the first period is one renewal
step. The notice deadline is `paperwork.schema.notice_deadline` (notice period, optionally "to month end")."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from ..paperwork.schema import add_months, notice_deadline, parse_period

INTERVALS = ("weekly", "monthly", "quarterly", "yearly")
RENEWALS = ("none", "monthly", "yearly")
INTENTS = ("keep", "cancel", "unused")
CATEGORIES = (
    "streaming", "phone", "internet", "insurance", "gym", "energy", "software", "news", "music",
    "transport", "storage", "other",
)  # fmt: skip
STEP = {"monthly": 1, "yearly": 12}
MAX_STEPS = 600


def monthly_cents(cents: int, interval: str) -> int:
    """Amount per `interval` expressed per month (rounded to a cent)."""
    if interval == "weekly":
        return round(cents * 52 / 12)
    if interval == "quarterly":
        return round(cents / 3)
    if interval == "yearly":
        return round(cents / 12)
    return cents


def yearly_cents(cents: int, interval: str) -> int:
    return {"weekly": cents * 52, "monthly": cents * 12, "quarterly": cents * 4, "yearly": cents}.get(
        interval, cents * 12
    )


def term_months(text: str) -> int:
    """'24 months' / '1 Jahr' -> months (a leftover of two weeks or more rounds up); '' -> 0."""
    if not (text or "").strip():
        return 0
    months, days = parse_period(text)
    return months + (1 if days >= 15 else 0)


@dataclass(frozen=True)
class Outlook:
    """Where a contract stands on a day. `end` = end of the current term (None: open-ended or unknown),
    `notice_by` = last day to give notice for that end."""

    end: date | None
    notice_by: date | None
    days_left: int | None
    """Days until `notice_by` (never negative: a missed deadline moves on to the next term)."""
    renews: bool = False
    ended: bool = False


def outlook(
    start: date,
    min_term: str,
    notice: str,
    renewal: str,
    today: date,
    *,
    end_of_month: bool = False,
    cancelled_for: date | None = None,
) -> Outlook:
    """The term end you can still leave at (its notice deadline is not over yet), with that deadline.
    A missed deadline rolls the contract into its next term (monthly/yearly); with renewal `none` a contract
    past its end is `ended`. `cancelled_for` = the end you already gave notice for: no more deadlines."""
    months = term_months(min_term)
    step = STEP.get(renewal, 0)
    span = months or step
    if not span:
        return Outlook(None, None, None)
    end = add_months(start, span)
    for n in range(1, MAX_STEPS + 1):
        if cancelled_for is not None and end >= cancelled_for:
            return Outlook(end, None, None, ended=end < today)
        try:
            by = notice_deadline(end, notice, end_of_month=end_of_month) if (notice or "").strip() else end
        except ValueError:
            by = end
        if by >= today:
            return Outlook(end, by, (by - today).days, renews=bool(step))
        if not step:
            return Outlook(end, None, None, ended=end < today)
        end = add_months(start, span + n * step)  # from the start: a 31st must not become a 28th for good
    return Outlook(None, None, None)
