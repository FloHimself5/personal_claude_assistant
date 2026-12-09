"""Cards: building from routine facts / task reports, interface plumbing, Discord LayoutView rendering."""

from __future__ import annotations

from datetime import datetime

from discord import ui

from personal_claude_assistant.channels.discord_cards import (
    ACCENTS,
    MAX_COMPONENTS,
    build_view,
    card_buttons,
    component_count,
)
from personal_claude_assistant.core.interfaces import (
    SAY_PREFIX,
    Card,
    CardButton,
    CardSection,
    OutgoingMessage,
    send_with_actions,
)
from personal_claude_assistant.delegation.report import Report, result_card
from personal_claude_assistant.routines.compose import build_card

NOW = datetime(2026, 12, 10, 7, 0)

FACTS = {
    "context": "Big day: dentist at 15:00.",
    "weather": {"city": "Testtown", "sky": "cloudy", "min": 3, "max": 8, "rain_pct": 20},
    "calendar": ["09:00 Standup", "15:00 Dentist"],
    "todos": {"overdue": ["tax form"], "today": ["buy milk"]},
    "stocks": ["ACME 10.00 +1.2%"],
    "football": ["FC Test 2–1 (W)"],
    "health": ["Sleep 7h", "RHR 55", "Steps 8000", "HRV 40"],
    "mail": {"summary": "3 personal\n5 newsletters"},
    "selfcheck": {"ok": 7, "total": 7},
}


def headings(card: Card) -> list[str]:
    return [s.heading for s in card.sections]


def test_briefing_card_from_facts() -> None:
    card = build_card("briefing", FACTS, NOW)
    assert card.title == "Good morning — Thursday, 10 Dec"
    assert "Big day" in card.subtitle and "cloudy, 3–8°C" in card.subtitle
    assert headings(card) == ["Today", "Todos", "Mail", "Markets & Football", "Health"]
    health = next(s for s in card.sections if s.heading == "Health")
    assert health.lines == ["Sleep 7h · RHR 55", "Steps 8000 · HRV 40"]
    assert card.footer == "Self-check 7/7 OK · weather Testtown"
    assert card.accent == "default"
    keys = [b.key for b in card.buttons]
    assert keys == [SAY_PREFIX + "Plan my day", SAY_PREFIX + "/calendar today", SAY_PREFIX + "/portfolio"]


def test_empty_sections_omitted() -> None:
    card = build_card("briefing", {"todos": {"overdue": [], "today": []}, "health": None}, NOW)
    assert card.sections == []
    assert card.subtitle == "" and card.footer == ""
    assert [b.label for b in card.buttons] == ["Plan my day"]  # no calendar / portfolio shortcuts
    assert build_card("evening", {"calendar": ["tomorrow 09:00 X"]}, NOW).buttons == []


def test_accent_rules() -> None:
    assert build_card("briefing", FACTS, NOW, needs_reply=1).accent == "attention"
    failed = dict(FACTS, selfcheck={"ok": 6, "total": 7})
    card = build_card("briefing", failed, NOW)
    assert card.accent == "attention" and card.footer.startswith("Self-check 6/7 FAILED")


def test_draft_buttons_come_first() -> None:
    card = build_card("briefing", FACTS, NOW, buttons=[CardButton("✍️ Draft reply: A")])
    assert card.buttons[0].key == "✍️ Draft reply: A"


def test_result_card_accent_by_status() -> None:
    ok = result_card("t1", "mail", Report(headline="Sorted 12", counts={"moved": "12"}, structured=True))
    assert ok.title == "Sorted 12" and ok.accent == "ok"
    assert ok.sections[0].lines == ["moved=12"] and "t1" in ok.footer
    ask = result_card("t1", "mail", Report(headline="h", needs_user=["Which folder?"]))
    assert ask.accent == "attention" and headings(ask) == ["Needs you"]
    assert result_card("t1", "mail", Report(status="failed", headline="h")).accent == "error"


def test_card_buttons_keep_available_and_append_actions() -> None:
    card = Card("t", buttons=[CardButton("Plan", SAY_PREFIX + "Plan"), CardButton("Gone")])
    keys = [b.key for b in card_buttons(card, ["Details · t1"])]
    assert keys == [SAY_PREFIX + "Plan", "Details · t1"]


async def test_discord_renderer_builds_layout_view() -> None:
    card = build_card("briefing", FACTS, NOW, buttons=[CardButton("Draft A")])
    buttons = card_buttons(card, ["Draft A"])
    view = build_view(card, buttons)
    assert isinstance(view, ui.LayoutView)
    (container,) = view.children
    assert isinstance(container, ui.Container)
    assert int(container.accent_colour) == ACCENTS["default"]
    texts = [i.content for i in view.walk_children() if isinstance(i, ui.TextDisplay)]
    assert texts[0].startswith("## Good morning") and texts[-1].startswith("-# Self-check")
    assert any(t.startswith("-# TODAY") for t in texts)
    labels = [i.label for i in view.walk_children() if isinstance(i, ui.Button)]
    assert labels == ["Draft A", "Plan my day", "Full calendar", "Portfolio"]
    assert view.total_children_count == component_count(card, buttons)


async def test_renderer_falls_back_when_over_limits() -> None:
    long = Card("t", sections=[CardSection("x", ["y" * 4100])])
    assert build_view(long, []) is None
    many = Card("t", sections=[CardSection(str(i), ["line"]) for i in range(MAX_COMPONENTS // 2)])
    assert build_view(many, []) is None


class FakeChannel:
    name = "fake"

    def __init__(self) -> None:
        self.sent: list[OutgoingMessage] = []
        self.actions: list[tuple[str, list[str], Card | None]] = []

    async def send(self, msg: OutgoingMessage) -> list[str]:
        self.sent.append(msg)
        return ["1"]

    async def send_actions(
        self, chat_id, text, actions, on_action, timeout=86400, once=False, reply_to=None, card=None
    ):
        self.actions.append((text, actions, card))
        return ["2"]


async def test_send_with_actions_passes_card() -> None:
    ch = FakeChannel()
    card = Card("t")

    async def cb() -> None: ...

    await send_with_actions(ch, "c", "text", None, card=card)  # type: ignore[arg-type]
    assert ch.sent[0].card is card and ch.sent[0].text == "text"
    await send_with_actions(ch, "c", "text", {"Go": cb}, card=card)  # type: ignore[arg-type]
    assert ch.actions == [("text", ["Go"], card)]


def test_lead_sentence_preferred_over_context_remark() -> None:
    from personal_claude_assistant.routines.compose import lead_sentence

    text = "**Good morning** — Thu 10.12.\n**Heads up:** dentist at 15:00. Rest is calm.\n• x"
    assert lead_sentence(text, "briefing") == "**Heads up:** dentist at 15:00."
    assert lead_sentence("**Good morning**\n**TODAY**\n", "briefing") == ""
    facts = {k: v for k, v in FACTS.items() if k != "context"}
    assert build_card("briefing", facts, NOW, lead="Calm day.").subtitle.startswith("Calm day.\n")
    assert build_card("briefing", FACTS, NOW, lead="Calm day.").subtitle.startswith("Calm day.\n")
    assert build_card("briefing", FACTS, NOW).subtitle.startswith("Big day")
