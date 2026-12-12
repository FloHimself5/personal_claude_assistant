"""Estimate of Claude 'extra usage' credits.

Neither the SDK rate-limit events nor the status-line file report the credit balance or spend, so this
tracks when credits were *in use* (a window at 100% with overage enabled) and prices the tokens consumed
in those intervals at API list prices. It is an estimate; exact figures live on claude.ai.
"""

from __future__ import annotations

import asyncio
import logging
import sqlite3
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from personal_claude_assistant.util.db import connect as locked_connect

from ..config import ModelPrice
from .claude_code import Entry, ScanCache, scan
from .events import UsageStore
from .plan import read_plan_file

log = logging.getLogger(__name__)

NOTE = "estimate at API list prices; exact figures on claude.ai"
WINDOW_LABELS = {"five_hour": "5-hour", "seven_day": "weekly"}


def record_credit_state(store: CreditStore | None, msg: Any) -> None:
    """Pass a RateLimitEvent's raw info to the store; never raises."""
    raw = getattr(getattr(msg, "rate_limit_info", None), "raw", None)
    if store is None or not isinstance(raw, dict):
        return
    try:
        store.record_bot(raw)
    except Exception:
        log.exception("could not record credit state")


def _num(v: Any) -> float | None:
    return float(v) if isinstance(v, int | float) and not isinstance(v, bool) else None


def _month_back(dt: datetime, months: int = 1) -> datetime:
    y, m = divmod(dt.year * 12 + dt.month - 1 - months, 12)
    year, month = y, m + 1
    for day in (dt.day, 30, 29, 28):
        try:
            return dt.replace(year=year, month=month, day=day)
        except ValueError:
            continue
    return dt


def _month_fwd(dt: datetime) -> datetime:
    return _month_back(dt, -1)


# --- pricing --------------------------------------------------------------------------------------


def price(model: str | None, tokens: dict[str, int], prices: dict[str, ModelPrice]) -> float | None:
    """USD for one request/run. tokens: input, cache_write_5m, cache_write_1h, cache_read, output.
    Unknown model -> None."""
    if not model:
        return None
    hits = [k for k in prices if model.startswith(k)]
    if not hits:
        return None
    p = prices[max(hits, key=len)]
    prompt = (
        tokens.get("input", 0)
        + tokens.get("cache_write_5m", 0)
        + tokens.get("cache_write_1h", 0)
        + tokens.get("cache_read", 0)
    )
    if p.long_context is not None and p.long_context_threshold and prompt > p.long_context_threshold:
        p = p.long_context
    total = (
        tokens.get("input", 0) * p.input
        + tokens.get("cache_write_5m", 0) * p.cache_write_5m
        + tokens.get("cache_write_1h", 0) * p.cache_write_1h
        + tokens.get("cache_read", 0) * p.cache_read
        + tokens.get("output", 0) * p.output
    )
    return total / 1_000_000


# --- store ----------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Interval:
    start: float
    end: float
    open: bool  # still running at `until`
    window: str


class CreditStore:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = locked_connect(path)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute(
            """CREATE TABLE IF NOT EXISTS credit_topups (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                amount_usd REAL NOT NULL, note TEXT NOT NULL DEFAULT '', ts REAL NOT NULL)"""
        )
        self._db.execute(
            """CREATE TABLE IF NOT EXISTS credit_state (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts REAL NOT NULL, source TEXT NOT NULL,
                overage_enabled INTEGER, overage_status TEXT, is_using_overage INTEGER,
                five_hour_util REAL, seven_day_util REAL, period_resets_at REAL,
                window TEXT, window_resets_at REAL)"""
        )
        self._db.execute("CREATE INDEX IF NOT EXISTS credit_state_ts ON credit_state (ts, id)")
        self._db.execute(
            """CREATE TABLE IF NOT EXISTS credit_calibrations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                amount REAL NOT NULL, note TEXT NOT NULL DEFAULT '', ts REAL NOT NULL)"""
        )
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS credit_rates (day TEXT NOT NULL, currency TEXT NOT NULL, "
            "rate REAL NOT NULL, PRIMARY KEY (day, currency))"
        )
        self._db.execute("CREATE TABLE IF NOT EXISTS credit_meta (key TEXT PRIMARY KEY, value TEXT)")
        self._db.commit()

    # top-ups
    def add_topup(self, amount_usd: float, note: str = "", ts: float | None = None) -> int:
        cur = self._db.execute(
            "INSERT INTO credit_topups (amount_usd, note, ts) VALUES (?,?,?)",
            (float(amount_usd), note, ts if ts is not None else time.time()),
        )
        self._db.commit()
        return int(cur.lastrowid or 0)

    def list_topups(self, since: datetime | float | None = None) -> list[dict[str, Any]]:
        t = since.timestamp() if isinstance(since, datetime) else (since or 0.0)
        rows = self._db.execute("SELECT * FROM credit_topups WHERE ts >= ? ORDER BY ts, id", (t,))
        return [dict(r) for r in rows]

    def undo_topup(self) -> dict[str, Any] | None:
        row = self._db.execute("SELECT * FROM credit_topups ORDER BY id DESC LIMIT 1").fetchone()
        if row is None:
            return None
        self._db.execute("DELETE FROM credit_topups WHERE id = ?", (row["id"],))
        self._db.commit()
        return dict(row)

    # calibration: the actual remaining balance read on claude.ai at time ts
    def add_calibration(self, amount: float, note: str = "", ts: float | None = None) -> int:
        cur = self._db.execute(
            "INSERT INTO credit_calibrations (amount, note, ts) VALUES (?,?,?)",
            (float(amount), note, ts if ts is not None else time.time()),
        )
        self._db.commit()
        return int(cur.lastrowid or 0)

    def last_calibration(self) -> dict[str, Any] | None:
        row = self._db.execute(
            "SELECT * FROM credit_calibrations ORDER BY ts DESC, id DESC LIMIT 1"
        ).fetchone()
        return dict(row) if row else None

    # exchange rates (USD -> currency), one per day
    def get_rate(self, day: str, currency: str) -> float | None:
        row = self._db.execute(
            "SELECT rate FROM credit_rates WHERE day = ? AND currency = ?", (day, currency)
        ).fetchone()
        return row[0] if row else None

    def last_rate(self, currency: str) -> float | None:
        row = self._db.execute(
            "SELECT rate FROM credit_rates WHERE currency = ? ORDER BY day DESC LIMIT 1", (currency,)
        ).fetchone()
        return row[0] if row else None

    def set_rate(self, day: str, currency: str, rate: float) -> None:
        self._db.execute("INSERT OR REPLACE INTO credit_rates VALUES (?,?,?)", (day, currency, rate))
        self._db.commit()

    # meta
    def get_meta(self, key: str) -> str | None:
        row = self._db.execute("SELECT value FROM credit_meta WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def set_meta(self, key: str, value: str) -> None:
        self._db.execute("INSERT OR REPLACE INTO credit_meta (key, value) VALUES (?,?)", (key, value))
        self._db.commit()

    # states
    def record_state(
        self,
        source: str,
        *,
        overage_enabled: bool | None,
        overage_status: str | None,
        is_using_overage: bool | None,
        five_hour_util: float | None,
        seven_day_util: float | None,
        period_resets_at: float | None,
        window: str | None = None,
        window_resets_at: float | None = None,
        ts: float | None = None,
    ) -> bool:
        """Insert a state row unless identical to the latest one. Utilization is a fraction (1.0 = 100%)."""
        vals = (
            None if overage_enabled is None else int(overage_enabled),
            overage_status,
            None if is_using_overage is None else int(is_using_overage),
            five_hour_util,
            seven_day_util,
            period_resets_at,
            window,
            window_resets_at,
        )
        last = self._db.execute("SELECT * FROM credit_state ORDER BY id DESC LIMIT 1").fetchone()
        if last is not None and tuple(last[k] for k in _CMP) == vals:
            return False
        self._db.execute(
            """INSERT INTO credit_state (ts, source, overage_enabled, overage_status, is_using_overage,
                five_hour_util, seven_day_util, period_resets_at, window, window_resets_at)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (ts if ts is not None else time.time(), source, *vals),
        )
        self._db.commit()
        return True

    def record_bot(self, raw: dict[str, Any], ts: float | None = None) -> bool:
        """Record a RateLimitEvent's `rate_limit_info.raw` dict."""
        if not isinstance(raw, dict) or "overageStatus" not in raw and "isUsingOverage" not in raw:
            return False
        wins: dict[str, dict] = {}
        uw = raw.get("unifiedWindows")
        if isinstance(uw, dict):
            wins = {k: v for k, v in uw.items() if isinstance(v, dict)}
        rtype = raw.get("rateLimitType")
        if rtype and rtype not in wins:
            wins[str(rtype)] = {"utilization": raw.get("utilization"), "resetsAt": raw.get("resetsAt")}
        util = {k: _num(wins.get(k, {}).get("utilization")) for k in ("five_hour", "seven_day")}
        using = bool(raw.get("isUsingOverage"))
        exhausted = [k for k in ("five_hour", "seven_day") if (util[k] or 0) >= 1.0]
        window, wreset = _exhausted_window(
            exhausted, {k: _num(wins.get(k, {}).get("resetsAt")) for k in exhausted}
        )
        if using and window is None:
            window = str(rtype) if rtype in WINDOW_LABELS else None
            wreset = _num(raw.get("resetsAt"))
        return self.record_state(
            "bot",
            overage_enabled=raw.get("overageEnabled") if "overageEnabled" in raw else None,
            overage_status=raw.get("overageStatus"),
            is_using_overage=using,
            five_hour_util=util["five_hour"],
            seven_day_util=util["seven_day"],
            period_resets_at=_num(raw.get("overageResetsAt")),
            window=window,
            window_resets_at=wreset,
            ts=ts,
        )

    def current_state(self) -> dict[str, Any] | None:
        row = self._db.execute("SELECT * FROM credit_state ORDER BY id DESC LIMIT 1").fetchone()
        return dict(row) if row else None

    def _states(self, since: float, until: float) -> list[sqlite3.Row]:
        """The states that can shape an interval reaching past `since`: from the last 'not using' state
        at or before `since` on. Whatever came before that state ended before it, so the minute poll
        does not load the whole history (the table gains a row with every change of a percentage)."""
        first = self._db.execute(
            "SELECT ts, id FROM credit_state WHERE ts <= ? AND COALESCE(is_using_overage, 0) = 0 "
            "ORDER BY ts DESC, id DESC LIMIT 1",
            (since,),
        ).fetchone()
        if first is None:
            return self._db.execute(
                "SELECT * FROM credit_state WHERE ts <= ? ORDER BY ts, id", (until,)
            ).fetchall()
        return self._db.execute(
            "SELECT * FROM credit_state WHERE ts <= ? AND (ts > ? OR (ts = ? AND id >= ?)) ORDER BY ts, id",
            (until, first["ts"], first["ts"], first["id"]),
        ).fetchall()

    def overage_intervals(self, since: datetime | float, until: datetime | float) -> list[Interval]:
        """Intervals in [since, until] where credits were in use. An interval ends at the first later
        state saying 'not using' or at the window reset time, whichever comes first."""
        t0 = since.timestamp() if isinstance(since, datetime) else float(since)
        t1 = until.timestamp() if isinstance(until, datetime) else float(until)
        raw: list[tuple[float, float, bool, str]] = []
        cur: tuple[float, float | None, str] | None = None  # start, window reset, window

        def close(end: float, is_open: bool) -> None:
            nonlocal cur
            if cur is not None:
                raw.append((cur[0], end, is_open, cur[2]))
            cur = None

        for s in self._states(t0, t1):
            using = _is_using(s)
            wr = s["window_resets_at"]
            if cur is not None and cur[1] is not None and s["ts"] >= cur[1]:
                close(cur[1], False)
            if using:
                if cur is None:
                    cur = (s["ts"], wr, s["window"] or "")
                elif wr is not None:
                    cur = (cur[0], wr, s["window"] or cur[2])
            elif cur is not None:
                close(s["ts"], False)
        if cur is not None:
            if cur[1] is not None and cur[1] <= t1:
                close(cur[1], False)
            else:
                close(t1, True)
        return [
            Interval(max(a, t0), min(b, t1), o, w)
            for a, b, o, w in raw
            if b > t0 and a <= t1 and min(b, t1) >= max(a, t0)
        ]


_CMP = (
    "overage_enabled",
    "overage_status",
    "is_using_overage",
    "five_hour_util",
    "seven_day_util",
    "period_resets_at",
    "window",
    "window_resets_at",
)


def _exhausted_window(
    exhausted: list[str], resets: dict[str, float | None]
) -> tuple[str | None, float | None]:
    """The window label (the later-resetting one) and reset time at which credits stop being billed."""
    if not exhausted:
        return None, None
    known = [(resets.get(k), k) for k in exhausted if resets.get(k) is not None]
    if not known:
        return exhausted[-1], None
    r, k = max(known)
    return k, r


def _is_using(s: sqlite3.Row) -> bool:
    if s["source"] == "bot":
        return bool(s["is_using_overage"])
    return bool(s["is_using_overage"])  # statusline rows are derived at record time


# --- estimate -------------------------------------------------------------------------------------

SYMBOLS = {"EUR": "€", "USD": "$", "GBP": "£"}


def money(amount: float, currency: str) -> str:
    sym = SYMBOLS.get(currency)
    return f"{sym}{amount:.2f}" if sym else f"{amount:.2f} {currency}"


def period_bounds(period_end: float | None, now: datetime) -> tuple[datetime, datetime | None]:
    """(start, end) of the credit period: monthly, ending at the reported overage reset."""
    if period_end is None:
        return datetime(now.year, now.month, 1, tzinfo=UTC), None
    end = datetime.fromtimestamp(period_end, UTC)
    while end <= now:  # stale reset time: roll forward by months
        end = _month_fwd(end)
    return _month_back(end), end


def estimate(
    store: CreditStore,
    usage_store: UsageStore | None,
    entries: list[Entry],
    prices: dict[str, ModelPrice],
    period_start: datetime,
    now: datetime,
    period_end: datetime | None = None,
    rate: float = 1.0,
    currency: str = "USD",
    rate_fallback: bool = False,
) -> dict[str, Any]:
    """Spend is priced in USD at list prices and converted with `rate`. If a calibration exists, the
    spend window starts at it: remaining = calibrated balance - spend since + top-ups since."""
    calib = store.last_calibration()
    start = datetime.fromtimestamp(calib["ts"], UTC) if calib else period_start
    intervals = store.overage_intervals(start, now)

    def inside(t: float) -> bool:
        return any(i.start <= t <= i.end for i in intervals)

    usd = {"claude_code": 0.0, "jarvis": 0.0, "agents": 0.0}
    unpriced = 0
    if intervals and usage_store is not None:
        for e in usage_store.events_between(start, now):
            if not inside(datetime.fromisoformat(e["ts"]).timestamp()):
                continue
            tok = {
                "input": e["input_tokens"],
                "cache_write_5m": e["cache_creation_tokens"],
                "cache_read": e["cache_read_tokens"],
                "output": e["output_tokens"],
            }
            cost = price(e["model"], tok, prices)
            if cost is None:
                unpriced += sum(tok.values())
            else:
                usd["agents" if e.get("agent") else "jarvis"] += cost
    if intervals:
        for en in entries:
            if en.source == "Jarvis" or en.source.startswith("agent:"):
                continue  # already counted from the bot's own usage events
            if not inside(en.ts.timestamp()):
                continue
            tok = {
                "input": en.input,
                "cache_write_5m": en.cache_creation - en.cache_creation_1h,
                "cache_write_1h": en.cache_creation_1h,
                "cache_read": en.cache_read,
                "output": en.output,
            }
            cost = price(en.model, tok, prices)
            if cost is None:
                unpriced += en.total
            else:
                usd["claude_code"] += cost
    by_source = {k: v * rate for k, v in usd.items()}
    spent = sum(by_source.values())
    topups = store.list_topups(start if calib else period_start)
    total = sum(t["amount_usd"] for t in topups)  # column name is legacy: amounts are in `currency`
    base = calib["amount"] if calib else 0.0
    return {
        "currency": currency,
        "rate": rate,
        "rate_fallback": rate_fallback,
        "spent_estimate": spent,
        "spent_estimate_usd": sum(usd.values()),
        "by_source": by_source,
        "unpriced_tokens": unpriced,
        "topups_total": total,
        "topups": topups,
        "calibration": calib,
        "remaining_estimate": (base if calib else 0.0) + total - spent,
        "period_start": period_start,
        "period_end": period_end,
        "spend_since": start,
        "using_now": any(i.open for i in intervals),
        "window": next((i.window for i in reversed(intervals) if i.open), None)
        or (store.current_state() or {}).get("window"),
    }


def format_summary(est: dict[str, Any], tz: Any = None) -> str:
    cur = est["currency"]
    cal = est["calibration"]
    src = est["by_source"]
    since = est["spend_since"].astimezone(tz)
    remaining = f"Estimated remaining: ≈ {money(est['remaining_estimate'], cur)}"
    if cal:
        at = datetime.fromtimestamp(cal["ts"], tz)
        remaining += f" (calibrated {at:%H:%M %d.%m.} at {money(cal['amount'], cur)})"
    ps, pe = est["period_start"], est["period_end"]
    lines = [
        f"Credit period: {ps:%d.%m.}–{pe:%d.%m.}" if pe else f"Credit period: since {ps:%d.%m.}",
        f"Top-ups: {money(est['topups_total'], cur)} ({len(est['topups'])})",
        remaining,
        f"Spent since {since:%H:%M %d.%m.} ≈ {money(est['spent_estimate'], cur)}: "
        f"Claude Code (you) {money(src['claude_code'], cur)}, Jarvis {money(src['jarvis'], cur)}, "
        f"agents {money(src['agents'], cur)}",
        f"In use now: {'yes' if est['using_now'] else 'no'}",
        f"Rate: 1 USD = {est['rate']:.4f} {cur}" + (" (fallback)" if est["rate_fallback"] else ""),
    ]
    if est["unpriced_tokens"]:
        lines.append(f"Unpriced tokens (unknown model): {est['unpriced_tokens']:,}")
    lines.append(f"-# {NOTE}")
    return "\n".join(lines)


def parse_amount(text: str) -> float | None:
    try:
        v = float(text.strip().lstrip("$€£").replace(",", "."))
    except ValueError:
        return None
    return v if v >= 0 else None


def _fetch_rate(currency: str) -> float:
    import json
    import urllib.request

    url = f"https://api.frankfurter.app/latest?from=USD&to={currency}"
    with urllib.request.urlopen(url, timeout=5) as r:  # noqa: S310 - fixed https URL
        return float(json.load(r)["rates"][currency])


# --- service --------------------------------------------------------------------------------------


class CreditService:
    """Polls the status-line file, builds the (cached) estimate and emits flip notices."""

    def __init__(
        self,
        store: CreditStore,
        usage_store: UsageStore | None,
        prices: dict[str, ModelPrice],
        plan_file: Path,
        projects_dir: Path,
        classify: Callable[[str], str],
        notice: bool = True,
        cache_seconds: float = 120,
        currency: str = "EUR",
        rate_fallback: float = 0.92,
        rate_fetcher: Callable[[str], float] | None = None,
    ) -> None:
        self.store, self.usage_store, self.prices = store, usage_store, prices
        self.plan_file, self.projects_dir, self.classify = plan_file, projects_dir, classify
        self.notice = notice
        self.cache_seconds = cache_seconds
        self.currency = currency.upper()
        self.rate_fallback = rate_fallback
        self.rate_fetcher = rate_fetcher or _fetch_rate
        self._cache: tuple[float, dict[str, Any]] | None = None
        self._scan_cache = ScanCache()
        self._last_updated = 0
        self._next_fetch = 0.0

    def rate(self, now: datetime) -> tuple[float, bool]:
        """(USD -> currency rate, is_fallback). Fetched once per day, cached in SQLite."""
        if self.currency == "USD":
            return 1.0, False
        day = now.date().isoformat()
        cached = self.store.get_rate(day, self.currency)
        if cached is not None:
            return cached, False
        if time.monotonic() >= self._next_fetch:
            try:
                r = float(self.rate_fetcher(self.currency))
                self.store.set_rate(day, self.currency, r)
                return r, False
            except Exception:
                log.warning("could not fetch USD/%s rate", self.currency)
                self._next_fetch = time.monotonic() + 3600
        last = self.store.last_rate(self.currency)
        return (last, False) if last is not None else (self.rate_fallback, True)

    def poll(self, now: float | None = None) -> bool:
        """Record the status-line file's state when it changed since the last poll."""
        now = time.time() if now is None else now
        pf = read_plan_file(self.plan_file)
        if pf is None or pf.updated_at == self._last_updated:
            return False
        self._last_updated = pf.updated_at
        util: dict[str, float] = {}
        resets: dict[str, float | None] = {}
        for name, w in pf.windows.items():
            rolled = w.resets_at is not None and w.resets_at <= now
            util[name] = 0.0 if rolled else w.percent / 100
            resets[name] = w.resets_at
        prev = self.store.current_state() or {}
        enabled = prev.get("overage_enabled")
        exhausted = [k for k, v in util.items() if v >= 1.0]
        window, wreset = _exhausted_window(exhausted, resets)
        return self.store.record_state(
            "statusline",
            overage_enabled=None if enabled is None else bool(enabled),
            overage_status=prev.get("overage_status"),
            is_using_overage=bool(enabled) and bool(exhausted),
            five_hour_util=util.get("five_hour"),
            seven_day_util=util.get("seven_day"),
            period_resets_at=prev.get("period_resets_at"),
            window=window,
            window_resets_at=wreset,
            ts=now,
        )

    def _estimate_sync(self, now: datetime) -> dict[str, Any]:
        state = self.store.current_state() or {}
        start, end = period_bounds(state.get("period_resets_at"), now)
        if end is None:
            topups = self.store.list_topups()
            if topups:
                start = min(start, datetime.fromtimestamp(topups[0]["ts"], UTC))
        calib = self.store.last_calibration()
        scan_from = datetime.fromtimestamp(calib["ts"], UTC) if calib else start
        entries: list[Entry] = []
        if self.store.overage_intervals(scan_from, now):
            entries = scan(self.projects_dir, scan_from, self.classify, self._scan_cache)
        rate, fb = self.rate(now)
        return estimate(
            self.store, self.usage_store, entries, self.prices, start, now, end, rate, self.currency, fb
        )

    async def aestimate(self, now: datetime | None = None, fresh: bool = False) -> dict[str, Any]:
        now = now or datetime.now(UTC)
        mono = time.monotonic()
        if not fresh and self._cache and mono - self._cache[0] < self.cache_seconds:
            return self._cache[1]
        est = await asyncio.to_thread(self._estimate_sync, now)
        self._cache = (mono, est)
        return est

    def invalidate(self) -> None:
        self._cache = None

    async def check_notice(self, now: datetime | None = None) -> str | None:
        """Text for a using_now flip (deduped via persisted flag), else None. No model call."""
        est = await self.aestimate(now, fresh=True)
        last = self.store.get_meta("notified_using") == "1"
        if est["using_now"] and not last:
            self.store.set_meta("notified_using", "1")
            return notice_text(est)
        if not est["using_now"] and last:
            self.store.set_meta("notified_using", "0")
            return "The allowance has reset; credits are no longer in use."
        return None

    async def run(
        self, stop: asyncio.Event, send: Callable[[str], Awaitable[None]], interval: float = 60
    ) -> None:
        while not stop.is_set():
            try:
                self.poll()
                if self.notice and (text := await self.check_notice()):
                    await send(text)
            except Exception:
                log.exception("credits poll failed")
            try:
                await asyncio.wait_for(stop.wait(), interval)
            except TimeoutError:
                pass


def notice_text(est: dict[str, Any]) -> str:
    which = WINDOW_LABELS.get(est.get("window") or "", "5-hour")
    known = est["topups_total"] > 0 or est["calibration"]
    left = f" (≈ {money(est['remaining_estimate'], est['currency'])} left by my estimate)" if known else ""
    return f"Sir, the {which} allowance is spent; we are now drawing on usage credits{left}."
