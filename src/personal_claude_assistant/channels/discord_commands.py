"""Native Discord slash commands that map 1:1 onto the router's text commands.

Each slash command only builds the equivalent text (e.g. `/portfolio buy` → "/portfolio buy SYM QTY PRICE");
the channel feeds that text through the normal message path, so the router stays the single source of logic.
No `from __future__ import annotations` here: discord.py inspects the callbacks' annotations at runtime.
"""

import logging
from collections.abc import Awaitable, Callable, Iterable
from typing import Literal

import discord
from discord import app_commands

log = logging.getLogger(__name__)

RunFn = Callable[[discord.Interaction, str, bool], Awaitable[None]]
"""(interaction, command text, ephemeral) -> handle it like a typed message."""
SuggestFn = Callable[[], Iterable[tuple[str, str]]]
"""Autocomplete source: (value, label) pairs."""

EPHEMERAL = frozenset({"status", "doctor", "help", "credits", "errors", "location", "phone"})
"""Router commands whose slash replies only the caller sees."""

AnyCommand = app_commands.Command | app_commands.Group


def num(x: float) -> str:
    """Compact number text the router's parsers accept (2.0 → "2", 1.5 → "1.5")."""
    return str(int(x)) if float(x).is_integer() else repr(float(x))


def command_text(name: str, *args: str | None) -> str:
    """ "/name arg1 arg2" with empty args dropped."""
    return " ".join(["/" + name, *(a.strip() for a in args if a and a.strip())])


def filter_choices(items: Iterable[tuple[str, str]], current: str, limit: int = 25) -> list[tuple[str, str]]:
    """Case-insensitive substring match on value or label; at most `limit` (Discord's max is 25)."""
    cur = current.strip().lower()
    out = [(v, label) for v, label in items if not cur or cur in v.lower() or cur in label.lower()]
    return out[:limit]


def build_commands(
    enabled: Iterable[str],
    run: RunFn,
    suggest: dict[str, SuggestFn] | None = None,
    is_allowed: Callable[[int], bool] = lambda _uid: True,
) -> list[AnyCommand]:
    """Slash commands for the router commands in `enabled` (e.g. `router.commands` keys).

    `suggest` keys: "done", "cancel", "portfolio", "routine", "files", "light" — autocomplete is skipped for
    missing keys."""
    names = set(enabled)
    suggest = suggest or {}

    def go(name: str):
        eph = name in EPHEMERAL

        async def call(interaction: discord.Interaction, text: str) -> None:
            await run(interaction, text, eph)

        return call

    def autocomplete(key: str):
        async def ac(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
            if not is_allowed(interaction.user.id):
                return []
            try:
                items = list(suggest[key]())
            except Exception:
                log.exception("slash autocomplete for %s failed", key)
                return []
            return [
                app_commands.Choice(name=label[:100], value=v[:100])
                for v, label in filter_choices(items, current)
            ]

        return ac

    def maybe_ac(cmd: app_commands.Command, param: str, key: str) -> app_commands.Command:
        return app_commands.autocomplete(**{param: autocomplete(key)})(cmd) if key in suggest else cmd

    out: list[AnyCommand] = []

    def simple(name: str, description: str) -> None:
        if name not in names:
            return
        send = go(name)

        async def cb(interaction: discord.Interaction) -> None:
            await send(interaction, command_text(name))

        out.append(app_commands.Command(name=name, description=description, callback=cb))

    simple("help", "List the assistant's commands")
    simple("status", "Model, session, tokens, cost")
    simple("new", "Summarize to notes, then start a fresh session")
    simple("todos", "Open todos")
    simple("tasks", "Delegated tasks")
    simple("rules", "Tool rules of the delegate agents")
    simple("routines", "Scheduled messages")
    simple("football", "Club results and fixtures")
    simple("doctor", "Run all self-checks now")
    simple("phone", "Android phone setup checklist (Tailscale, OwnTracks)")
    simple("cook", "What can I cook with what's in stock?")

    if "shop" in names:
        send_shop = go("shop")

        @app_commands.command(name="shop", description="Shopping list: show, add, mark bought")
        @app_commands.describe(
            action="list (default), add, done or remove", items="e.g. '2 l Milch, Eier' or a name/#id"
        )
        @app_commands.choices(
            action=[app_commands.Choice(name=a, value=a) for a in ("list", "add", "done", "remove", "clear")]
        )
        async def shop(
            interaction: discord.Interaction, action: str | None = None, items: str | None = None
        ) -> None:
            await send_shop(interaction, command_text("shop", None if action == "list" else action, items))

        out.append(shop)

    if "stock" in names:
        send_stock = go("stock")

        @app_commands.command(name="stock", description="Kitchen stock by location")
        @app_commands.describe(filter="storage, fridge, freezer or a product name (empty = all)")
        async def stock(interaction: discord.Interaction, filter: str | None = None) -> None:
            await send_stock(interaction, command_text("stock", filter))

        out.append(stock)

    if "errors" in names:
        send_errors = go("errors")

        @app_commands.command(name="errors", description="Recent errors, grouped")
        @app_commands.describe(hours="Look back this many hours (default 24)")
        async def errors(interaction: discord.Interaction, hours: int | None = None) -> None:
            await send_errors(interaction, command_text("errors", str(hours) if hours else None))

        out.append(errors)

    if "location" in names:
        send_location = go("location")

        @app_commands.command(
            name="location", description="Phone location: status, pause, where, saved places, set home"
        )
        @app_commands.describe(
            action="status (default), pause, resume, where, zones or sethome", hours="Pause for hours"
        )
        @app_commands.choices(
            action=[
                app_commands.Choice(name=a, value=a)
                for a in ("status", "pause", "resume", "where", "zones", "sethome")
            ]
        )
        async def location(
            interaction: discord.Interaction, action: str | None = None, hours: float | None = None
        ) -> None:
            h = f"{hours:g}" if hours and action == "pause" else None
            await send_location(interaction, command_text("location", action, h))

        out.append(location)

    if "files" in names:
        send_files = go("files")

        @app_commands.command(name="files", description="Library files: search, send, open on Mac")
        @app_commands.describe(query="Search words (empty = newest)", category="Only this category")
        async def files(
            interaction: discord.Interaction, query: str | None = None, category: str | None = None
        ) -> None:
            cat = f"category:{category.strip()}" if category and category.strip() else None
            await send_files(interaction, command_text("files", query, cat))

        out.append(maybe_ac(files, "category", "files"))

    if "light" in names:
        send_light = go("light")

        @app_commands.command(name="light", description="Hue lights: status, on/off, %, color, scene")
        @app_commands.describe(
            action="on, off, 50%, a color or a scene (empty = status card)",
            target="Light, room or zone (default: all)",
        )
        async def light(
            interaction: discord.Interaction, action: str | None = None, target: str | None = None
        ) -> None:
            await send_light(interaction, command_text("light", action, target))

        out.append(maybe_ac(light, "target", "light"))

    if "model" in names:
        send_model = go("model")

        @app_commands.command(name="model", description="Show or switch the model")
        @app_commands.describe(alias="Model alias, or 'default'; empty = show current")
        async def model(interaction: discord.Interaction, alias: str | None = None) -> None:
            await send_model(interaction, command_text("model", alias))

        out.append(model)

    if "done" in names:
        send_done = go("done")

        @app_commands.command(name="done", description="Mark a todo as done")
        @app_commands.describe(todo="Todo id")
        async def done(interaction: discord.Interaction, todo: str) -> None:
            await send_done(interaction, command_text("done", todo))

        out.append(maybe_ac(done, "todo", "done"))

    if "cancel" in names:
        send_cancel = go("cancel")

        @app_commands.command(name="cancel", description="Cancel a delegated task")
        @app_commands.describe(task="Task id")
        async def cancel(interaction: discord.Interaction, task: str) -> None:
            await send_cancel(interaction, command_text("cancel", task))

        out.append(maybe_ac(cancel, "task", "cancel"))

    if "calendar" in names:
        send_cal = go("calendar")

        @app_commands.command(name="calendar", description="Agenda")
        @app_commands.describe(when="Which days")
        async def calendar(
            interaction: discord.Interaction, when: Literal["today", "tomorrow", "week"] = "today"
        ) -> None:
            await send_cal(interaction, command_text("calendar", when))

        out.append(calendar)

    if "routine" in names:
        send_routine = go("routine")
        routine = app_commands.Group(name="routine", description="Run a routine now")

        @routine.command(name="run", description="Run a routine now")
        @app_commands.describe(name="Routine id or briefing|evening|weekly|mailreview")
        async def routine_run(interaction: discord.Interaction, name: str) -> None:
            await send_routine(interaction, command_text("routine", "run", name))

        maybe_ac(routine_run, "name", "routine")
        out.append(routine)

    if "credits" in names:
        send_cr = go("credits")
        credits = app_commands.Group(name="credits", description="Extra-usage credits")

        @credits.command(name="show", description="Credit estimate")
        async def credits_show(interaction: discord.Interaction) -> None:
            await send_cr(interaction, command_text("credits"))

        @credits.command(name="add", description="Record a top-up")
        @app_commands.describe(amount="Top-up amount", note="Optional note")
        async def credits_add(
            interaction: discord.Interaction, amount: float, note: str | None = None
        ) -> None:
            await send_cr(interaction, command_text("credits", "add", num(amount), note))

        @credits.command(name="set", description="Calibrate: credits remaining right now")
        @app_commands.describe(remaining="Remaining amount", note="Optional note")
        async def credits_set(
            interaction: discord.Interaction, remaining: float, note: str | None = None
        ) -> None:
            await send_cr(interaction, command_text("credits", "set", num(remaining), note))

        @credits.command(name="undo", description="Remove the last top-up")
        async def credits_undo(interaction: discord.Interaction) -> None:
            await send_cr(interaction, command_text("credits", "undo"))

        out.append(credits)

    if "portfolio" in names:
        send_pf = go("portfolio")
        portfolio = app_commands.Group(name="portfolio", description="Holdings and P/L")

        @portfolio.command(name="show", description="Holdings table with P/L")
        async def portfolio_show(interaction: discord.Interaction) -> None:
            await send_pf(interaction, command_text("portfolio"))

        def trade(verb: str, description: str) -> app_commands.Command:
            @portfolio.command(name=verb, description=description)
            @app_commands.describe(symbol="Symbol, WKN or ISIN", quantity="Quantity", price="Price per unit")
            async def cb(
                interaction: discord.Interaction, symbol: str, quantity: float, price: float
            ) -> None:
                await send_pf(interaction, command_text("portfolio", verb, symbol, num(quantity), num(price)))

            return cb

        trade("set", "Set a position (quantity and average price)")
        maybe_ac(trade("buy", "Record a buy"), "symbol", "portfolio")
        maybe_ac(trade("sell", "Record a sell"), "symbol", "portfolio")

        @portfolio.command(name="remove", description="Remove a position")
        @app_commands.describe(symbol="Symbol")
        async def portfolio_remove(interaction: discord.Interaction, symbol: str) -> None:
            await send_pf(interaction, command_text("portfolio", "remove", symbol))

        maybe_ac(portfolio_remove, "symbol", "portfolio")
        out.append(portfolio)

    if "context" in names:
        send_ctx = go("context")
        context = app_commands.Group(name="context", description="Day-context remarks")
        for verb, description in (("on", "Turn on"), ("off", "Turn off"), ("status", "Show status")):

            def sub(verb: str = verb) -> Callable[[discord.Interaction], Awaitable[None]]:
                async def cb(interaction: discord.Interaction) -> None:
                    await send_ctx(interaction, command_text("context", verb))

                return cb

            context.add_command(app_commands.Command(name=verb, description=description, callback=sub()))
        out.append(context)

    return out
