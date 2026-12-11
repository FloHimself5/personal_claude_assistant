"""Direct commands: `/interests [add|mute|unmute|forget|why|spoiler] ...` and `/football` (alias over the team
interests when no football config owns that command)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from ..core.interfaces import CommandHandler, IncomingMessage
from .capture import Capture
from .model import split_hint
from .service import InterestsService

USAGE = (
    "`/interests` lists them · `/interests add <name> [(kind)]` · `/interests mute <name> [days]` · "
    "`/interests unmute <name>` · `/interests forget <name>` · `/interests why <name>` · "
    "`/interests spoiler <name> on|off`"
)


def interests_command(svc: InterestsService) -> CommandHandler:
    async def cmd(msg: IncomingMessage, arg: str) -> str:
        sub, _, rest = arg.strip().partition(" ")
        sub, rest = sub.lower(), rest.strip()
        if not sub or sub == "list":
            return svc.list_text()
        if sub == "help":
            return USAGE
        if sub == "add":
            if not rest:
                return USAGE
            name, kind = split_hint(rest)
            return await capture_reply(svc, msg, Capture("add", name, kind))
        if sub in ("forget", "mute", "unmute", "why", "spoiler"):
            days, flag = 7, None
            words = rest.split()
            if sub == "mute" and words and words[-1].isdigit():
                days, rest = int(words[-1]), " ".join(words[:-1])
            if sub == "spoiler" and words and words[-1].lower() in ("on", "off"):
                flag, rest = words[-1].lower() == "on", " ".join(words[:-1])
            if sub == "why":
                return svc.why_text(rest)
            it = svc.resolve(rest)
            if it is None:
                return f"No interest called “{rest}”. {USAGE}"
            if sub == "forget":
                svc.forget(it.id)
                return f"Forgot {it.name}."
            if sub == "mute":
                m = svc.mute(it.id, days)
                return f"Muted {it.name} until {m.muted_until if m else '?'}."
            if sub == "unmute":
                svc.unmute(it.id)
                return f"{it.name} is back in For you."
            on = (not it.spoiler) if flag is None else flag
            svc.store.update(it.id, spoiler=on)
            return f"Spoiler guard for {it.name}: {'on' if on else 'off'}."
        return USAGE

    return cmd


async def capture_reply(svc: InterestsService, msg: IncomingMessage, cap: Capture) -> str:
    """Post the confirm card for `cap` in the message's chat; "" = posted (handled), else a reply text."""
    ch = svc.channels.get(msg.channel)
    if cap.action == "forget":
        it = svc.resolve(cap.name)
        if it is None:
            return f"“{cap.name}” is not one of your interests."
        if ch is None:
            svc.forget(it.id)
            return f"Forgot {it.name}."
        await svc.propose_forget(ch, msg.chat_id, it)
        return ""
    draft = svc.draft(cap.name, cap.kind, cap.strength)
    if ch is None:
        it = svc.add(draft["name"], draft["kind"], draft["strength"])
        return f"Following {it.name}."
    await svc.propose(ch, msg.chat_id, draft)
    return ""


def football_command(svc: InterestsService, kv: Any = None, transport: Any = None) -> CommandHandler:
    """`/football`: last result + next match for every team interest (the old command's output)."""

    async def cmd(msg: IncomingMessage, arg: str) -> str:
        from ..football.service import FootballService
        from .sources.football import leagues_of

        teams = [SimpleNamespace(team=i.name, leagues=leagues_of(i)) for i in svc.football_teams()]
        if not teams:
            return "No club followed yet. Say “I'm a fan of <club>”."
        lines = await FootballService(teams, kv, transport, svc.tz).lines(svc.clock())
        return "\n".join(lines) if lines else "No recent result or upcoming match found."

    return cmd
