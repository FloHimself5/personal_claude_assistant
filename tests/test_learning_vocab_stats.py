from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from personal_claude_assistant.learning import fsrs
from personal_claude_assistant.learning.session import finish_session, review_card
from personal_claude_assistant.learning.stats import activity_map, weekly_report
from personal_claude_assistant.learning.store import LearningStore
from personal_claude_assistant.learning.vocab import extract_vocab

NOW = datetime(2026, 12, 10, 10, 0, tzinfo=UTC)
D = date(2026, 12, 10)


def test_vocab_basic_dedup_known():
    out = extract_vocab(
        shopping=["Milch", "2 kg Kartoffeln", "milch", "Brot"],
        ingredients=["500 g Mehl", "1 EL Olivenöl", "Brot"],
        route_words=["Umsteigen", "Gleis 4"],
        known=["brot"],
    )
    assert out == ["Milch", "Kartoffeln", "Mehl", "Olivenöl", "Umsteigen", "Gleis"]


def test_vocab_privacy():
    out = extract_vocab(
        shopping=[
            "mail me at anna.mueller@example.com",
            "https://shop.example/x",
            "www.evil.de",
            "Tel 0170123456",
        ],
        events=[
            "Zahnarzt mit Dr. Schneider",
            "Geburtstag Anna",
            "Meeting bei Firma Hauptstraße 5",
            "Konzert @ Olympiahalle",
            "Termin Müller",
        ],
        route_words=["Hauptstraße", "Bahnhofstr", "Bus"],
        blocklist=["Anna", "Müller"],
    )
    assert {"Zahnarzt", "Geburtstag", "Meeting", "Konzert", "Termin", "Bus"} <= set(out)
    joined = " ".join(out).lower()
    for leak in (
        "@",
        "example",
        "anna",
        "mueller",
        "müller",
        "schneider",
        "olympia",
        "haupt",
        "firma",
        "0170",
        "evil",
    ):
        assert leak not in joined


def test_vocab_limit_and_numbers_only():
    assert extract_vocab(shopping=["123", "4,5 kg"]) == []
    assert len(extract_vocab(shopping=[f"wort{'x' * i}" for i in range(1, 50)], limit=5)) <= 5


def _seed():
    s = LearningStore()
    s.add_card("pain", "Brot", tags=["food"], now=NOW - timedelta(days=2))
    s.add_card("lait", "Milch", tags=["food"], now=NOW - timedelta(days=2))
    s.add_card("gare", "Bahnhof", tags=["travel"], now=NOW - timedelta(days=30))
    return s


def test_weekly_report_and_weak_tags():
    s = _seed()
    for _ in range(3):
        review_card(s, 1, fsrs.GOOD, NOW, D)
        review_card(s, 3, fsrs.AGAIN, NOW, D)
    finish_session(s, day=D, minutes=12, ratings=[3, 3, 3, 1, 1, 1])
    finish_session(s, day=D - timedelta(days=20), minutes=30)
    r = weekly_report(s, D)
    assert r["minutes"] == 12 and r["sessions"] == 1
    assert r["new_words"] == 2 and r["reviews"] == 6 and r["recall_pct"] == 50
    assert r["weak_tags"] == ["travel"]
    assert r["levels"]["read"] == "A1"


def test_weekly_report_empty():
    r = weekly_report(LearningStore(), D)
    assert r["recall_pct"] is None and r["weak_tags"] == [] and r["minutes"] == 0


def test_activity_map_intensity():
    s = LearningStore()
    s.update_settings(daily_goal_min=10)
    s.add_session(D, 10)
    s.add_session(D - timedelta(days=1), 5)
    s.add_session(D - timedelta(days=2), 2)
    s.add_session(D - timedelta(days=3), 8)
    m = activity_map(s, D, days=7)
    assert len(m) == 7 and m[-1]["day"] == D and m[0]["day"] == D - timedelta(days=6)
    by = {x["day"]: x["intensity"] for x in m}
    assert by[D] == 4 and by[D - timedelta(days=1)] == 2 and by[D - timedelta(days=2)] == 1
    assert by[D - timedelta(days=3)] == 3 and by[D - timedelta(days=6)] == 0
