"""Self-contained model calls (classify, split, extract, vocabulary) go out with the minimal system prompt:
the persona, the feature notes, MEMORY.md and the recent daily notes are neither needed nor sent."""

from types import SimpleNamespace

from personal_claude_assistant.capture.feature import CaptureFeature
from personal_claude_assistant.kitchen.recipe_import import model_extractor
from personal_claude_assistant.learning.feature import LearningFeature
from personal_claude_assistant.memo.feature import MemoFeature


class RecordingAgent:
    def __init__(self, answer: str | None = "todo") -> None:
        self.answer = answer
        self.calls: list[dict] = []

    async def oneshot(self, prompt, *, source, ref, model=None, images=None, minimal=False):
        self.calls.append({"prompt": prompt, "source": source, "images": images, "minimal": minimal})
        return self.answer


def _ctx(agent):
    return SimpleNamespace(agent=agent, settings=SimpleNamespace(agent=SimpleNamespace(models={})))


async def test_capture_classify_is_minimal():
    agent, feature = RecordingAgent("Todo."), CaptureFeature()
    feature.ctx = _ctx(agent)
    assert await feature._classify("call the plumber") == "todo"
    assert [c["minimal"] for c in agent.calls] == [True]


async def test_memo_split_is_minimal():
    agent, feature = RecordingAgent("{}"), MemoFeature()
    feature.ctx, feature.cfg = _ctx(agent), SimpleNamespace(model=None)
    assert await feature._ask("split this") == "{}"
    assert [c["minimal"] for c in agent.calls] == [True]


async def test_recipe_extract_is_minimal_and_passes_the_pages():
    agent = RecordingAgent(None)
    extract = model_extractor(agent)
    assert await extract("extract", []) == ""  # no answer: empty text, no images argument
    assert await extract("extract", [{"type": "image"}]) == ""
    assert [(c["minimal"], c["images"]) for c in agent.calls] == [(True, None), (True, [{"type": "image"}])]


async def test_learning_calls_are_minimal():
    agent, feature = RecordingAgent("bonjour | hallo"), LearningFeature()
    feature.svc = SimpleNamespace(oneshot=None)
    feature.started(SimpleNamespace(agent=agent))
    assert await feature.svc.oneshot("one phrase", source="learning", ref="phrase") == "bonjour | hallo"
    assert agent.calls == [{"prompt": "one phrase", "source": "learning", "images": None, "minimal": True}]
