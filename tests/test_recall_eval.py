"""M02 recall eval: ~30 known (fictional) facts spread over notes, summaries, archive, open items and topic
files; 25 questions; recall@5 scored locally (no model). Also measures the injected memory_context size
before (whole MEMORY.md) and after the topic split (profile + open items + recent notes)."""

from datetime import datetime
from pathlib import Path

from test_memory_upkeep import answer
from test_routines import FakeAgent

from personal_claude_assistant.core.prompt import build_memory_context
from personal_claude_assistant.memory.recall_eval import Question, evaluate, load_questions
from personal_claude_assistant.routines.memory_upkeep import run_upkeep

NOW = datetime(2026, 3, 30, 3, 30)

NOTES = {
    "memory/2026-03-29.md": (
        "# 2026-03-29\n\n- 09:10 booked a table at the Italian restaurant Da Rosa for Saturday 19:00\n"
        "- 11:30 the plumber comes Tuesday morning to fix the kitchen sink\n"
        "- 17:00 neighbour Tom borrowed the ladder\n"
        "\n## Conversation summary 21:00\n- the user plans to run the city half marathon in May\n"
        "- decided to switch the electricity provider to a green tariff\n"
    ),
    "memory/2026-03-28.md": "# 2026-03-28\n\n- 08:00 car inspection due in August\n",
    "memory/archive/2025-10-12.md": (
        "# 2025-10-12\n\n- 10:00 bought winter tyres at Garage Nord, stored there\n"
        "- 15:00 the wifi router was replaced with a mesh system\n"
    ),
    "memory/archive/2025-11-20.md": (
        "# 2025-11-20\n\n- 09:00 doctor said vitamin D levels were low, take supplements in winter\n"
        "- 12:00 passport expires in March 2027\n- 18:00 sister Mia's birthday is on 14 July\n"
    ),
    "memory/archive/2026-01-05.md": (
        "# 2026-01-05\n\n- 10:00 the bike was repaired at Velo Werk, new chain\n"
        "- 11:00 paid the annual car insurance, 412 euros\n"
        "\n## Conversation summary 20:00\n- grandmother Erna moved to a care home in Lindau\n"
    ),
    "memory/open.md": (
        "# Open follow-ups\n\n- send the signed rental contract to the landlord\n"
        "- return the library book about bird watching\n"
    ),
    "MEMORY.md": (
        "# Memory\n\n## About the user\n- the user is a secondary school teacher for maths and physics\n"
        "## Family and friends\n- brother Leo works as a nurse in Hamburg\n- best friend Sara has two cats\n"
        "- colleague Jonas is the team lead for the Atlas project\n"
        "## Places\n- home is a flat on the third floor without elevator\n"
        "- favourite bakery is Kornkammer near the station\n- gym membership at FitBox, Lindenstrasse\n"
        "## Preferences\n- drinks oat milk, no cow milk\n- prefers window seats on trains\n"
        "- vegetarian since 2019\n- likes jazz, especially piano trios\n"
        "## Projects\n- project Atlas launches in June\n- learning Spanish with a weekly tandem partner\n"
        "- renovating the balcony: new planters and lights\n"
    ),
}

QUESTIONS = [
    Question("q01", "When is the dinner reservation at Da Rosa?", "Da Rosa"),
    Question("q02", "When is the plumber coming?", "plumber"),
    Question("q03", "Who borrowed something from us?", "ladder"),
    Question("q04", "Is the user running a marathon this year?", "half marathon"),
    Question("q05", "What did we decide about electricity?", "electricity"),
    Question("q06", "When is the car inspection due?", "inspection"),
    Question("q07", "Where are the winter tyres stored?", "winter tyres"),
    Question("q08", "What did the doctor say about vitamin D?", "vitamin D"),
    Question("q09", "Is my passport still valid next year?", "passport"),
    Question("q10", "When is Mia's birthday?", "birthday"),
    Question("q11", "Where was the bike repaired?", "Velo Werk"),
    Question("q12", "How much did the car insurance cost?", "insurance"),
    Question("q13", "Where does grandmother Erna live now?", "Erna"),
    Question("q14", "What do I still need to send to the landlord?", "landlord"),
    Question("q15", "Which library book do I have to return?", "library book"),
    Question("q16", "What is Leo's job?", "Leo works"),
    Question("q17", "How many cats does Sara have?", "Sara"),
    Question("q18", "Who leads the Atlas team?", "Jonas"),
    Question("q19", "Which floor is the flat on?", "third floor"),
    Question("q20", "Which bakery do I like best?", "Kornkammer"),
    Question("q21", "Which milk does the user drink?", "oat milk"),
    Question("q22", "Window or aisle seat on the train?", "window seats"),
    Question("q23", "Since when is the user vegetarian?", "vegetarian"),
    Question("q24", "What music does the user like?", "jazz"),
    Question("q25", "What subjects does the user teach?", "teacher"),
]
PROFILE = "- the user is a secondary school teacher for maths and physics\n- vegetarian, drinks oat milk"


def fixture_ws(root: Path) -> Path:
    ws = root / "ws"
    for rel, text in NOTES.items():
        (ws / rel).parent.mkdir(parents=True, exist_ok=True)
        (ws / rel).write_text(text, encoding="utf-8")
    return ws


async def test_recall_at_5_on_fixture(tmp_path):
    ws = fixture_ws(tmp_path)
    before = build_memory_context(ws, ["MEMORY.md"], NOW.date(), 2)
    agent = FakeAgent(text=answer(profile=PROFILE, open_=NOTES["memory/open.md"]))
    await run_upkeep(ws, NOW, agent, None, 14)
    after = build_memory_context(ws, ["MEMORY.md"], NOW.date(), 2)
    print(f"memory_context chars: before={len(before)} after={len(after)}")
    assert len(after) < len(before)
    score, misses = evaluate(ws, QUESTIONS, k=5)
    print(f"recall@5={score:.2f} misses={misses}")
    assert score >= 0.8, misses


async def test_eval_before_migration_and_question_file(tmp_path):
    ws = fixture_ws(tmp_path)
    score, _ = evaluate(ws, QUESTIONS, k=5)  # hand-kept MEMORY.md is indexed too
    assert score >= 0.8
    qfile = tmp_path / "q.json"
    qfile.write_text('[{"id": "a", "question": "plumber", "expect": "plumber"}]')
    assert load_questions(qfile) == [Question("a", "plumber", "plumber")]
    assert evaluate(ws, load_questions(qfile)) == (1.0, [])
    assert not (ws / "memory" / "facts.db").exists()  # read-only: the eval index lives in memory
